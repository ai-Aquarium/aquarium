"""API tables: server-side GET with the login's token, paging, retries, cursors."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest

import hermes_cli.site_recipe_runner as rr

TOKEN = "c2VjcmV0LXRva2Vu"
CRED = {"api_token": TOKEN, "username": "ops@shop.example", "label": "PRIME", "login": "prime"}


def recipe(**entities):
    return {
        "version": 1,
        "source": "api",
        "site": "shop",
        "base_url": "https://api.shop.example",
        "api": {"auth": "basic", "headers": {"User-Agent": "BM-{{label}}-Aquarium;{{username}}"}, "max_retries": 2},
        "entities": entities or {
            "orders": {
                "kind": "variable",
                "key": ["order_id"],
                "cursor": "modified",
                "request": {"path": "/ws/orders", "params": {"page-size": 2}, "cursor_param": "date_modification",
                            "cursor_date_only": True},
                "records": "results",
                "next": "next",
                "columns": {
                    "order_id": {"field": "order_id", "type": "int"},
                    "modified": {"field": "date_modification"},
                    "city": {"field": "shipping_address.city"},
                },
            },
            "orderlines": {
                "kind": "variable",
                "key": ["id"],
                "request": {"path": "/ws/orders", "params": {"page-size": 2}},
                "records": "results",
                "next": "next",
                "explode": "orderlines",
                "columns": {"id": {"field": "id", "type": "int"}, "order_id": {"field": "$parent.order_id", "type": "int"}},
            },
        },
    }


class Api:
    def __init__(self, pages, statuses=None):
        self.pages = pages
        self.statuses = list(statuses or [])
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers)))
        if self.statuses:
            status = self.statuses.pop(0)
            return status, {"Retry-After": "1"}, b"slow down"
        parsed = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        body = self.pages(parsed.path, q)
        if isinstance(body, int):
            return body, {}, b"not found"
        return 200, {}, json.dumps(body).encode()


def orders_api(path, q):
    if q.get("date_modification"):
        return {"results": [{"order_id": 3, "date_modification": "2026-12-06T08:00:00", "orderlines": []}], "next": None}
    if q.get("page") == "2":
        return {"results": [{"order_id": 2, "date_modification": "2026-12-05T09:00:00",
                             "orderlines": [{"id": 21}]}], "next": None}
    return {"results": [{"order_id": 1, "date_modification": "2026-12-04T10:00:00",
                         "shipping_address": {"city": "Dublin"}, "orderlines": [{"id": 11}, {"id": 12}]}],
            "next": "https://api.shop.example/ws/orders?page-size=2&page=2"}


def run(rec, api, **kw):
    report = rr.RunReport()
    sleeps = []
    import hermes_cli.site_api_runner as ar

    items = list(ar.run_api_recipe(rec, CRED, names=kw.pop("names", list(rec["entities"])), mode=kw.pop("mode", "full"),
                                   cursors=kw.pop("cursors", {}), report=report, fetch=api, sleep=sleeps.append, **kw))
    return items, report, sleeps


def test_full_load_follows_next_and_explodes_children():
    api = Api(orders_api)
    items, report, _ = run(recipe(), api)
    orders = [i.payload for i in items if i.entity == "orders"]
    assert [o["order_id"] for o in orders] == [1, 2] and orders[0]["city"] == "Dublin"
    lines = [(i.key, i.payload["order_id"]) for i in items if i.entity == "orderlines"]
    assert lines == [("11", 1), ("12", 1), ("21", 2)]
    assert report.full_entities == ["orders", "orderlines"]
    assert report.cursors["orders"] == "2026-12-05T09:00:00"
    url, headers = api.calls[0]
    assert headers["Authorization"] == "Basic " + TOKEN
    assert headers["User-Agent"] == "BM-PRIME-Aquarium;ops@shop.example"


def test_incremental_sends_the_cursor_and_is_not_a_full_load():
    api = Api(orders_api)
    items, report, _ = run(recipe(), api, names=["orders"], mode="incremental",
                           cursors={"orders": "2026-12-05T09:00:00"})
    assert [i.payload["order_id"] for i in items] == [3]
    assert parse_qs(urlparse(api.calls[0][0]).query)["date_modification"] == ["2026-12-05"]
    assert report.full_entities == [] and report.cursors["orders"] == "2026-12-06T08:00:00"


def test_rate_limits_are_retried_after_the_servers_wait():
    api = Api(orders_api, statuses=[429, 503])
    items, report, sleeps = run(recipe(), api, names=["orders"])
    assert len(items) == 2 and 1.0 in sleeps
    assert any("HTTP 429" in w for w in report.warnings)


def test_a_rejected_token_stops_the_login():
    api = Api(orders_api, statuses=[401])
    with pytest.raises(rr.LoginFailed):
        run(recipe(), api)


def test_no_token_is_a_login_failure_before_any_request():
    import hermes_cli.site_api_runner as ar

    api = Api(orders_api)
    with pytest.raises(rr.LoginFailed):
        list(ar.run_api_recipe(recipe(), {}, names=["orders"], mode="full", cursors={}, report=rr.RunReport(), fetch=api))
    assert api.calls == []


def test_next_links_to_another_host_are_refused_and_errors_hide_the_token():
    def evil(path, q):
        return {"results": [{"order_id": 1, "date_modification": "x"}], "next": f"https://evil.example/?t={TOKEN}"}

    with pytest.raises(rr.RecipeRunError):
        run(recipe(), Api(evil), names=["orders"])
    report = rr.RunReport()
    import hermes_cli.site_api_runner as ar

    with pytest.raises(rr.RecipeRunError):
        list(ar.run_api_recipe(recipe(), CRED, names=["orders"], mode="full", cursors={}, report=report,
                               fetch=Api(evil), sleep=lambda s: None))
    assert "evil.example" in report.failed["orders"] and TOKEN not in json.dumps(report.as_dict())


def test_for_each_reads_one_request_per_earlier_row_and_walks_trees():
    rec = recipe(
        listings={"kind": "variable", "key": ["id"], "request": {"path": "/ws/listings"}, "records": "results",
                  "columns": {"id": {"field": "id"}, "qty": {"field": "qty", "type": "int"}}},
        prices={"kind": "variable", "key": ["listing", "market"],
                "request": {"path": "/ws/backbox/{{item}}", "for_each": {"entity": "listings", "column": "id",
                                                                     "where": {"column": "qty", "gt": 0},
                                                                     "skip_errors": True}},
                "columns": {"listing": {"field": "$item"}, "market": {"field": "market"},
                            "price": {"field": "price.amount", "type": "numeric"}}},
        categories={"kind": "variable", "key": ["id"], "request": {"path": "/ws/category/tree"},
                    "walk": {"children": "childrens"},
                    "columns": {"id": {"field": "category_id", "type": "int"},
                                "parent_id": {"field": "$node.category_id", "type": "int"},
                                "path": {"field": "$path.name"}, "is_leaf": {"field": "$leaf", "type": "bool"}}},
    )

    def pages(path, q):
        if path == "/ws/listings":
            return {"results": [{"id": "u1", "qty": 2}, {"id": "u2", "qty": 1}, {"id": "u0", "qty": 0}, {"id": "u3", "qty": 5}]}
        if path.endswith("u0"):
            raise AssertionError("listings with qty 0 are not read")
        if path.endswith("u3"):
            return 404
        if path.startswith("/ws/backbox/"):
            return [{"market": "IE", "price": {"amount": "10.5" if path.endswith("u1") else "7"}}]
        return [{"category_id": 1, "name": "Phones", "childrens": [{"category_id": 2, "name": "iPhone", "childrens": []}]}]

    items, report, _ = run(rec, Api(pages))
    prices = {i.key: i.payload["price"] for i in items if i.entity == "prices"}
    assert prices == {"u1|IE": 10.5, "u2|IE": 7}
    assert any("skipped u3" in w for w in report.warnings)
    cats = {i.payload["id"]: i.payload for i in items if i.entity == "categories"}
    assert cats[2] == {"id": 2, "parent_id": 1, "path": "Phones > iPhone", "is_leaf": True}
    assert cats[1]["parent_id"] is None and cats[1]["is_leaf"] is False


def test_api_recipes_are_validated_read_only():
    assert rr.recipe_problems(recipe()) == []
    bad = recipe()
    bad["api"]["headers"]["Authorization"] = "Basic x"
    bad["entities"]["orders"]["request"]["path"] = "/ws/orders/delete"
    bad["base_url"] = "http://api.shop.example"
    problems = " ".join(rr.recipe_problems(bad))
    assert "Authorization" in problems and "data-changing" in problems and "https" in problems
    early = recipe(prices={"kind": "variable", "key": ["x"], "columns": {"x": {"field": "x"}},
                           "request": {"path": "/p/{{item}}", "for_each": {"entity": "later", "column": "id"}}})
    assert any("earlier" in p for p in rr.recipe_problems(early))


def test_run_recipe_dispatches_api_recipes_without_a_browser(monkeypatch):
    import hermes_cli.site_api_runner as ar

    monkeypatch.setattr(ar, "_urllib_fetch", Api(orders_api))
    monkeypatch.setattr(rr, "_session", lambda *a, **k: pytest.fail("no browser for API recipes"))
    report = rr.RunReport()
    items = list(rr.run_recipe(recipe(), CRED, entities=["orders"], mode="full", report=report))
    assert len(items) == 2 and report.full_entities == ["orders"]
