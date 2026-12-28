"""Owner/admin link decisions, the preview click test, and how both reach the parity verdict."""

from __future__ import annotations

import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import app_clone_api, needs_you
from hermes_cli.app_clone_clicks import click_test_preview
from hermes_cli.app_clone_compare import build_parity_report
from hermes_cli.app_clone_links import _url_key, link_decisions, pending_link_decisions, record_link_decisions
from hermes_cli.app_clone_spec import build_clone_spec, generate_spec_for_clone, render_clone_spec_markdown
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore

SOURCE = "https://example.com/"
IANA = "https://iana.org/help/example-domains"
DOCS = "https://docs.example.com/start"
INVITE = "https://partner.test/join?token=[REDACTED]"
DEV = "http://127.0.0.1:39123/apps-dev/example-clone"
ORIGINAL = f'<h1>About us</h1><a href="{IANA}">Learn more</a><a href="{DOCS}">Docs</a><a href="/">Home</a>'
ASKED = ORIGINAL + '<a href="https://partner.test/join?token=abc123">Join</a>'
ABOUT = '<a href="#about">Learn more</a><section id="about">About</section>'
OWNER = SimpleNamespace(user_id="u1", role="owner", is_owner=True, display="Yan")
MEMBER = SimpleNamespace(user_id="u2", role="member", is_owner=False, display="Mo")


def _capture(url: str, html: str) -> dict:
    meta = {"transaction_id": "tx", "url": {"url": url}, "resource_type": "document"}
    return {
        "evidence_id": "ev_1",
        "predicate_type": "rea.browser-scenario-capture",
        "normalized_result": {
            "events": {
                "items": [{**meta, "kind": "request", "method": "GET"}, {**meta, "kind": "response", "status": 200}]
            },
            "steps": [
                {
                    "step_index": 0,
                    "step_id": "goto-0",
                    "action": "goto",
                    "after_url": {"url": url},
                    "artifacts": {"dom": {"value": {"text": html}}},
                }
            ],
        },
    }


def _override(**changes) -> dict:
    return {"target": IANA, "action": "replace", "replacement": "#about", "reason": "Stay here", "approved_by": "Yan", **changes}


def _report(clone_html: str, *, original: str = f'<a href="{IANA}">Learn more</a>', **kwargs) -> dict:
    return build_parity_report(
        build_clone_spec([_capture(SOURCE, original)]),
        [_capture(f"{DEV}/", clone_html)],
        slug="example-clone",
        **kwargs,
    )


def _click(url: str, effect: str, **changes) -> dict:
    return {"page": "/apps-dev/example-clone/", "label": "Learn more", "url": url, "effect": effect, "opened": "", **changes}


@pytest.fixture()
def seeded(tmp_path: Path):
    """A clone with two plain external links and one redacted link."""
    store, ev_store = AppCloneStore(tmp_path / "clones.db"), EvidenceStore(tmp_path / "evidence")
    rec = store.create(
        requester="u2", source_urls=[SOURCE], allowed_origins=["https://example.com"], permission_statement="Mine."
    )
    ev_store.write_raw(rec.id, "scenario.evidence.json", json.dumps(_capture(SOURCE, ASKED)))
    generate_spec_for_clone(rec.id, store=store, evidence_store=ev_store)
    store.update_status(rec.id, "analyzed")
    return store, ev_store, rec.id


# ── Decisions ───────────────────────────────────────────────────────────────


def test_only_links_that_cannot_be_copied_as_is_need_a_decision():
    html = ORIGINAL + (
        '<a href="/join?token=abc">Join</a><a href="mailto:a@b.co">Mail</a><a href="#x">Jump</a>'
        '<a href="https://docs.example.com/u/a@b.co">Profile</a><a href="file:///etc/hosts">File</a>'
        '<a href="http://[broken">Broken</a>'
    )
    spec = build_clone_spec([_capture(SOURCE, html)])
    rows = link_decisions(spec, source_urls=[SOURCE])
    assert [(r["labels"], r["owner_site"], r["redacted"]) for r in rows] == [
        (["Profile"], True, True),
        (["Join"], False, True),
        (["File"], False, False),
        (["Broken"], False, False),
    ]
    every = {r["target"] for r in link_decisions(spec, source_urls=[SOURCE], pending_only=False)}
    assert {IANA, DOCS} < every


def test_spec_without_link_kinds_asks_nothing():
    spec = {"screens": [{"path": "/", "nav_links": [{"label": "Learn more", "path": "/help/example-domains"}]}]}
    assert link_decisions(spec) == []


@pytest.mark.parametrize("target", [IANA, "webcal://example.com/events.ics"])
def test_approved_replacement_that_was_not_built_fails(target):
    html = f'<a href="{target}">Learn more</a>'
    report = _report(html, original=html, link_overrides=[_override(target=target)])
    (item,) = report["links"]["items"]
    assert (item["status"], item["approval"]) == ("missing", None)
    assert "approved replacement `#about`" in item["detail"]
    assert _report(ABOUT, original=html, link_overrides=[_override(target=target)])["summary"]["passed"] is True


def test_removing_a_private_link_leaves_its_public_counterpart():
    html = f'<a href="{IANA}?token=abc123">Join</a><a href="{IANA}">Learn more</a>'
    removal = _override(target=f"{IANA}?token=[REDACTED]", action="remove", replacement=None)
    report = _report(f'<a href="{IANA}">Learn more</a>', original=html, link_overrides=[removal])
    assert [i["status"] for i in report["links"]["items"]] == ["replaced", "covered"]
    assert report["summary"]["passed"] is True


def test_decision_on_an_unparseable_address_does_not_break_parity():
    html = f'<a href="http://[broken">Broken</a><a href="{IANA}">Learn more</a>'
    removal = _override(target="http://[broken", action="remove", replacement=None)
    assert link_decisions(build_clone_spec([_capture(SOURCE, html)]), [removal]) == []
    report = _report(f'<a href="{IANA}">Learn more</a>', original=html, link_overrides=[removal])
    assert [i["status"] for i in report["links"]["items"]] == ["replaced", "covered"]


def test_external_link_is_kept_by_default_and_not_recorded_as_approved(tmp_path):
    store, ev_store = AppCloneStore(tmp_path / "clones.db"), EvidenceStore(tmp_path / "evidence")
    rec = store.create(
        requester="u2", source_urls=[SOURCE], allowed_origins=["https://example.com"], permission_statement="Mine."
    )
    ev_store.write_raw(rec.id, "scenario.evidence.json", json.dumps(_capture(SOURCE, ORIGINAL)))
    spec = generate_spec_for_clone(rec.id, store=store, evidence_store=ev_store)["spec"]
    store.update_status(rec.id, "analyzed")
    assert needs_you.pending_clone_link_decisions(OWNER, store=store, evidence_store=ev_store) == []
    assert not (store.get(rec.id).metadata or {}).get("link_overrides")
    assert "keep their original target by default" in render_clone_spec_markdown(spec)

    (kept,) = _report(f'<a href="{IANA}">Learn more</a>')["links"]["items"]
    assert (kept["status"], kept["detail"], kept["approval"]) == ("covered", "kept original target by default", None)
    assert _report(ABOUT)["summary"]["passed"] is False

    # A person can still decide on it, and that wins over the default.
    record_link_decisions(
        rec.id,
        [{"target": IANA, "action": "replace", "replacement": "#about", "reason": "Stay here"}],
        approved_by="Yan",
        store=store,
        evidence_store=ev_store,
    )
    saved = store.get(rec.id).metadata["link_overrides"]
    (item,) = _report(ABOUT, link_overrides=saved)["links"]["items"]
    assert (item["status"], item["approval"]["approved_by"]) == ("replaced", "Yan")


def test_urls_that_differ_by_a_slash_are_decided_separately():
    html = f'<a href="{IANA}">Learn more</a><a href="{IANA}/">Read on</a>'
    keep = _override(action="keep", replacement=None)
    removal = _override(target=f"{IANA}/", action="remove", replacement=None)
    report = _report(f'<a href="{IANA}">Learn more</a>', original=html, link_overrides=[removal, keep])
    assert [i["status"] for i in report["links"]["items"]] == ["covered", "replaced"]


def test_needs_you_entry_until_every_link_is_decided(seeded):
    store, ev_store, clone_id = seeded

    def entries(principal=OWNER):
        return needs_you.pending_clone_link_decisions(principal, store=store, evidence_store=ev_store)

    assert entries(MEMBER) == []
    (item,) = entries()
    assert item["source"] == "clone_link_decision" and item["severity"] == "approval"
    assert [link["target"] for link in item["context"]["clone_links"]] == [INVITE]
    assert item["context"]["clone_sections"] == ["#about-us"]

    record_link_decisions(
        clone_id, [{"target": DOCS, "action": "keep"}], approved_by="Yan", store=store, evidence_store=ev_store
    )
    assert [link["target"] for link in entries()[0]["context"]["clone_links"]] == [INVITE]
    record_link_decisions(
        clone_id,
        [{"target": INVITE, "action": "remove", "reason": "Not ours"}],
        approved_by="Yan",
        store=store,
        evidence_store=ev_store,
    )
    assert entries() == []

    spec = generate_spec_for_clone(clone_id, store=store, evidence_store=ev_store)["spec"]
    markdown = render_clone_spec_markdown(spec)
    assert "| keep the original target | Keep the original target | Yan |" in markdown
    assert "| remove the link | Not ours | Yan |" in markdown


@pytest.mark.parametrize(
    "bad",
    [
        {"target": "https://other.example/", "action": "keep"},
        {"target": IANA, "action": "explode"},
        {"target": IANA, "action": "remove"},
        {"target": IANA, "action": "replace", "reason": "r"},
        {"target": IANA, "action": "replace", "replacement": "#", "reason": "r"},
        {"target": IANA, "action": "replace", "replacement": "javascript:x", "reason": "r"},
    ],
)
def test_invalid_answer_stores_nothing(seeded, bad):
    store, ev_store, clone_id = seeded
    with pytest.raises(ValueError):
        record_link_decisions(
            clone_id, [{"target": DOCS, "action": "keep"}, bad], approved_by="Yan", store=store, evidence_store=ev_store
        )
    assert not store.get(clone_id).metadata.get("link_overrides")
    assert len(pending_link_decisions(store.get(clone_id), ev_store)) == 1


def test_api_records_who_reason_and_time(seeded, monkeypatch):
    store, ev_store, clone_id = seeded

    async def principal(_request):
        return OWNER

    monkeypatch.setattr(app_clone_api, "_principal", principal)
    monkeypatch.setattr(app_clone_api, "_get_store", lambda: store)
    monkeypatch.setattr(app_clone_api, "_get_evidence_store", lambda: ev_store)
    app = FastAPI()
    app.include_router(app_clone_api.router)
    for dep in next(r for r in app_clone_api.router.routes if r.path.endswith("/link-decisions")).dependencies:
        app.dependency_overrides[dep.dependency] = lambda: None
    client = TestClient(app)
    url = f"/api/app-clones/{clone_id}/link-decisions"
    body = {"decisions": [{"target": IANA, "action": "replace", "replacement": "#about", "reason": "Stay here"}]}
    res = client.post(url, json=body)
    assert res.status_code == 200
    assert [p["target"] for p in res.json()["pending"]] == [INVITE]
    (saved,) = store.get(clone_id).metadata["link_overrides"]
    assert (saved["approved_by"], saved["approved_by_id"], saved["reason"]) == ("Yan", "u1", "Stay here")
    assert saved["approved_at"]
    assert client.post(url, json={"decisions": [{"target": IANA, "action": "remove"}]}).status_code == 400
    assert client.post("/api/app-clones/clone_x/link-decisions", json=body).status_code == 404


# ── Parity with click results ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "html,target,click,override,status",
    [
        (ABOUT, "#about", {"effect": "none"}, _override(), "no_effect"),
        (ABOUT, "#about", {"effect": "scrolled"}, _override(), "replaced"),
        (ABOUT, "#about", {"effect": "changed"}, _override(), "replaced"),
        (ABOUT, "#about", {"effect": "inconclusive"}, _override(), "unverified"),
        (f'<a href="{IANA}">Learn more</a>', IANA, {"effect": "navigated", "opened": IANA}, None, "covered"),
        (f'<a href="{IANA}">Learn more</a>', IANA, {"effect": "navigated", "opened": "https://x.test/"}, None, "dead"),
        (f'<a href="{IANA}">Learn more</a>', IANA, {"effect": "navigated", "opened": IANA + "?a=1"}, None, "dead"),
        (ABOUT, "#about", {"effect": "navigated", "opened": f"{DEV}/other"}, _override(), "dead"),
        (f'<a href="{IANA}">Learn more</a>', IANA, {"effect": "none"}, None, "no_effect"),
        (f'<a href="{IANA}">Learn more</a>', IANA, {"effect": "not_clickable"}, None, "no_effect"),
    ],
)
def test_click_effect_decides_the_status(html, target, click, override, status):
    url = f"{DEV}/{target}" if target.startswith("#") else target
    report = _report(html, link_overrides=[override] if override else None, link_clicks=[_click(url, **click)])
    (item,) = report["links"]["items"]
    assert item["status"] == status
    assert item["clone_target"] == target
    assert report["summary"]["passed"] is (status not in ("no_effect", "dead"))
    assert bool(item["approval"]) is (status == "replaced")


def test_in_app_link_that_opens_another_route_is_dead():
    original = '<a href="/pricing">Pricing</a>'
    clone = f'<a href="{DEV}/pricing">Pricing</a>'

    def status(opened: str) -> str:
        click = _click(f"{DEV}/pricing", "navigated", label="Pricing", opened=opened)
        return _report(clone, original=original, link_clicks=[click])["links"]["items"][0]["status"]

    assert status(f"{DEV}/pricing/") == "covered"
    assert status(f"{DEV}/about") == "dead"


def test_percent_encoding_does_not_make_a_working_link_dead():
    target = f"{IANA}#使用條款"
    click = _click(target, "navigated", opened=f"{IANA}#%E4%BD%BF%E7%94%A8%E6%A2%9D%E6%AC%BE")
    html = f'<a href="{target}">Learn more</a>'
    assert _report(html, original=html, link_clicks=[click])["summary"]["passed"] is True


@pytest.mark.parametrize(
    "one,other,same",
    [
        ("https://x.test/a%2fb", "https://x.test/a%2Fb/", True),
        ("https://x.test/a%2Fb", "https://x.test/a/b", False),
        ("https://x.test/報告", "https://x.test/%E5%A0%B1%E5%91%8A", True),
        ("https://x.test/#/invite?token=[REDACTED]", "https://x.test/#/invite", True),
        ("https://x.test/#/invite?token=[REDACTED]", "https://x.test/", False),
        ("https://x.test/#/s?a=1&a=2", "https://x.test/#/s?a=2&a=1", False),
        ("https://x.test/?a=1&a=2", "https://x.test/?a=2&a=1", False),
        ("https://x.test/?a=1&b=2", "https://x.test/?b=2&a=1", True),
        ("https://x.test/join/[REDACTED]", "https://x.test/join", True),
        ("https://x.test/docs/report-[REDACTED]", "https://x.test/docs", False),
    ],
)
def test_which_targets_count_as_the_same(one, other, same):
    assert (_url_key(one) == _url_key(other)) is same


@pytest.mark.parametrize("suffix", ["?token=abc123", "#token=abc123", "#a=1&token=abc123"])
def test_link_kept_without_its_private_code_passes(suffix):
    original = f'<a href="{IANA}{suffix}">Learn more</a>'
    (row,) = link_decisions(build_clone_spec([_capture(SOURCE, original)]))
    assert row["redacted"]
    keep = _override(target=row["target"], action="keep", replacement=None)
    clean = IANA + suffix.replace("token=abc123", "").rstrip("?#&")
    assert _report(f'<a href="{clean}">Learn more</a>', original=original, link_overrides=[keep])["summary"]["passed"]
    wrong = f'<a href="{IANA}/other">Learn more</a>'
    assert not _report(wrong, original=original, link_overrides=[keep])["summary"]["passed"]


def test_one_working_copy_of_a_hidden_link_is_enough():
    html = f'<a href="{IANA}">Learn more</a>' * 2
    clicks = [_click(IANA, "not_clickable"), _click(IANA, "navigated", opened=IANA)]
    assert _report(html, link_clicks=clicks)["summary"]["passed"] is True


def test_approved_removal_passes_only_when_the_link_is_gone():
    removal = _override(action="remove", replacement=None)
    gone = _report("<p>Hi</p>", link_overrides=[removal])
    assert gone["links"]["items"][0]["approval"]["approved_by"] == "Yan"
    assert gone["summary"]["passed"] is True
    assert _report(f'<a href="{IANA}">Learn more</a>', link_overrides=[removal])["summary"]["passed"] is False


def test_removal_is_not_blamed_on_a_kept_link_with_the_same_label():
    html = f'<a href="{IANA}">Learn more</a><a href="{DOCS}">Learn more</a>'
    removal = _override(action="remove", replacement=None)
    report = _report(f'<a href="{DOCS}">Learn more</a>', original=html, link_overrides=[removal])
    assert [i["status"] for i in report["links"]["items"]] == ["replaced", "covered"]
    assert _report(html, original=html, link_overrides=[removal])["summary"]["passed"] is False


# ── Real browser ────────────────────────────────────────────────────────────

_CHROME = os.environ.get("AQUARIUM_TEST_CHROME") or next(
    (p for p in map(shutil.which, ("google-chrome-stable", "chromium", "chromium-browser")) if p), None
)

_PAGE = f"""
<style>#lit:target{{background:gold}}</style>
<a href="{IANA}">Off-site</a> <a href="{IANA}" target="_blank">New tab</a> <a href="/two">Two</a>
<a href="#about">Dead jump</a> <a href="#lit">Lit jump</a> <a href="#">Hash</a>
<a href="#menu" onclick="document.getElementById('m').textContent='open'">Menu</a>
<a href="/hidden" style="display:none">Hidden</a>
<section id="about">About</section><section id="lit">Lit</section><p id="m">.</p>
"""


_BASE_PAGE = '<base href="/app/"><a href="three">Three</a>'


@pytest.mark.skipif(_CHROME is None, reason="needs Chrome")
def test_clicks_in_a_real_browser():
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.end_headers()
            self.wfile.write((_BASE_PAGE if self.path == "/based" else _PAGE).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        results = click_test_preview(_CHROME, [f"http://127.0.0.1:{server.server_port}/"])
        based = click_test_preview(_CHROME, [f"http://127.0.0.1:{server.server_port}/based"])
    finally:
        server.shutdown()
        server.server_close()
    assert {r["label"]: r["effect"] for r in results} == {
        "Off-site": "navigated",
        "New tab": "navigated",
        "Two": "navigated",
        "Dead jump": "none",
        "Lit jump": "changed",
        "Hash": "none",
        "Menu": "changed",
        "Hidden": "not_clickable",
    }
    assert [r["opened"] for r in results[:2]] == [IANA, IANA]
    assert "/two" not in seen
    assert based[0]["url"].endswith("/app/three") and based[0]["opened"] == based[0]["url"]
