"""Link capture in the clone spec, link parity, and person-approved replacements."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from hermes_cli import app_clone_links
from hermes_cli.app_clone_compare import (
    _static_preview_routes,
    build_parity_report,
    compare_clone_to_app,
    render_parity_report_markdown,
)
from hermes_cli.app_clone_links import cmd_clone_link_override
from hermes_cli.app_clone_spec import build_clone_spec, generate_spec_for_clone, render_clone_spec_markdown
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore

SOURCE = "https://example.com/"
IANA = "https://iana.org/help/example-domains"
DEV = "http://127.0.0.1:39123/apps-dev/example-clone"
ORIGINAL_HTML = f'<h1>Example Domain</h1><p><a href="{IANA}">Learn more</a></p>'
ABOUT_HTML = '<a href="#about">Learn more</a><section id="about">About</section>'


def _capture(pages: dict[str, str], *, statuses: dict[str, int] | None = None, ev_id: str = "ev_1") -> dict:
    events, steps = [], []
    for idx, (url, html) in enumerate(pages.items()):
        meta = {"transaction_id": f"tx{idx}", "url": {"url": url}, "resource_type": "document"}
        events += [
            {**meta, "kind": "request", "method": "GET"},
            {**meta, "kind": "response", "status": (statuses or {}).get(url, 200)},
        ]
        steps.append(
            {
                "step_index": idx,
                "step_id": f"goto-{idx}",
                "action": "goto",
                "after_url": {"url": url},
                "artifacts": {"dom": {"value": {"text": html}}},
            }
        )
    return {
        "evidence_id": ev_id,
        "predicate_type": "rea.browser-scenario-capture",
        "normalized_result": {"events": {"items": events}, "steps": steps},
    }


def _links(html: str, url: str = SOURCE) -> list[dict]:
    return build_clone_spec([_capture({url: html})])["screens"][0]["nav_links"]


def _report(original: str, clone_pages: dict[str, str], **kwargs) -> dict:
    statuses = kwargs.pop("statuses", None)
    return build_parity_report(
        build_clone_spec([_capture({SOURCE: original})]),
        [_capture({f"{DEV}{path}": html for path, html in clone_pages.items()}, statuses=statuses)],
        slug="example-clone",
        **kwargs,
    )


def _statuses(report: dict) -> dict[str, str]:
    return {i["label"]: i["status"] for i in report["links"]["items"]}


# ── Spec ────────────────────────────────────────────────────────────────────


def test_external_link_keeps_host_kind_and_evidence():
    spec = build_clone_spec([_capture({SOURCE: ORIGINAL_HTML}, ev_id="ev_abc")])
    [link] = spec["screens"][0]["nav_links"]
    assert link == {
        "label": "Learn more",
        "url": IANA,
        "path": "/help/example-domains",
        "kind": "external",
        "provenance": "observed",
        "evidence_ids": ["ev_abc"],
    }
    md = render_clone_spec_markdown(spec)
    assert "### Links on `/`" in md
    assert f"| Learn more | `{IANA}` | external |" in md


@pytest.mark.parametrize(
    ("href", "url", "kind"),
    [
        ("/about", "https://example.com/about", "same-origin"),
        ("team?tab=a", "https://example.com/docs/team?tab=a", "same-origin"),
        ("http://example.com/x", "http://example.com/x", "same-origin"),
        ("//cdn.example.net/x", "https://cdn.example.net/x", "external"),
        ("https://sub.example.com/", "https://sub.example.com/", "external"),
        ("mailto:alice@corp.com", "mailto:[REDACTED_EMAIL]", "external"),
        ("#s", "https://example.com/docs/#s", "fragment"),
        ("/docs/#s", "https://example.com/docs/#s", "fragment"),
        ("/#s", "https://example.com/#s", "same-origin"),
        ("#", "#", "placeholder"),
        ("javascript:void(0)", "javascript:", "placeholder"),
        ("http://[broken", "", "unknown"),
    ],
)
def test_links_resolve_against_page_and_are_classified(href: str, url: str, kind: str):
    [link] = _links(f"<a href='{href}'>x</a>", "https://example.com/docs/")
    assert (link["url"], link["kind"]) == (url, kind)


def test_link_parsing_handles_base_unquoted_and_icon_links():
    links = _links('<base href="/app/"><a href=one?a=1&amp;b=2>One</a><a href="two"><img alt="Two"></a>')
    assert [(l["url"], l["label"]) for l in links] == [
        ("https://example.com/app/one?a=1&b=2", "One"),
        ("https://example.com/app/two", "Two"),
    ]


def test_link_targets_never_leak_secrets():
    dumped = json.dumps(
        _links(
            '<a href="https://bob:hunter2pw@other.com/p?api_key=topsecret1&q=ok#access_token=topsecret2">a</a>'
            '<a href="ftp://bob:hunter2pw@files.com/x">b</a>'
            '<a href="javascript:login(\'topsecret3\')">c</a>'
        )
    )
    for secret in ("hunter2pw", "topsecret1", "topsecret2", "topsecret3"):
        assert secret not in dumped
    assert "https://other.com/p" in dumped and "q=ok" in dumped


# ── Parity ──────────────────────────────────────────────────────────────────


def test_about_anchor_substituted_for_external_link_fails():
    report = _report(ORIGINAL_HTML, {"/": ABOUT_HTML})
    assert report["routes"]["missing"] == [] and report["endpoints"]["missing"] == []
    assert _statuses(report) == {"Learn more": "dead"}
    assert report["summary"]["passed"] is False
    assert any(IANA in w and "#about" in w for w in report["review_warnings"])
    md = render_parity_report_markdown(report)
    assert "NEEDS ATTENTION" in md and IANA in md


def test_kept_external_link_passes():
    report = _report(ORIGINAL_HTML, {"/": f'<a href="{IANA}/" target="_blank">Read on</a>'})
    assert _statuses(report) == {"Learn more": "covered"}
    assert report["summary"]["passed"] is True
    assert report["review_warnings"] == []


@pytest.mark.parametrize(
    "clone_html",
    [
        "<p>no link</p>",
        '<a href="#">Learn more</a>',
        '<a href="javascript:void(0)">Learn more</a>',
        '<a href="#gone">Learn more</a>',
        '<a href="https://other.example/">Learn more</a>',
        '<a href="/apps-dev/example-clone/help/example-domains">Learn more</a>',
    ],
)
def test_missing_or_wrong_external_link_fails(clone_html: str):
    assert _report(ORIGINAL_HTML, {"/": clone_html})["summary"]["passed"] is False


ABOUT_LINK = '<a href="/about">About</a>'


@pytest.mark.parametrize(
    ("pages", "statuses", "passed"),
    [
        ({"/": '<a href="/apps-dev/example-clone/about">About</a>', "/about": "ok"}, None, True),
        ({"/": "<p>menu not in DOM</p>", "/about": "ok"}, None, True),
        ({"/": "<p>none</p>"}, None, False),
        ({"/": '<a href="#">About</a>', "/about": "ok"}, None, False),
        ({"/": '<a href="/about">About</a>'}, None, False),
        (
            {"/": '<a href="/apps-dev/example-clone/about">About</a>', "/about": "404"},
            {f"{DEV}/about": 404},
            False,
        ),
    ],
    ids=["linked", "served", "absent", "placeholder", "leaves-base-path", "route-404"],
)
def test_same_origin_link_needs_a_served_route(pages, statuses, passed):
    assert _report(ABOUT_LINK, pages, statuses=statuses)["summary"]["passed"] is passed


def test_served_route_does_not_stand_in_for_an_approved_replacement():
    override = {"target": f"{SOURCE}about", "replacement": "#team", "reason": "r", "approved_by": "yan"}
    pages = {"/": "<p>menu not in DOM</p>", "/about": "ok"}
    assert _statuses(_report(ABOUT_LINK, pages)) == {"About": "covered"}
    assert _statuses(_report(ABOUT_LINK, pages, link_overrides=[override])) == {"About": "missing"}


def test_replacing_a_private_same_site_link_leaves_its_public_counterpart():
    original = '<a href="/join?token=abc123">Invite</a><a href="/join">Join</a>'
    private = next(link["url"] for link in _links(original) if "REDACTED" in link["url"])
    override = {"target": private, "replacement": "#about", "reason": "r", "approved_by": "yan"}
    home = '<a href="#about">Invite</a><h2 id="about">About</h2><a href="/apps-dev/example-clone/join">Join</a>'
    report = _report(original, {"/": home, "/join": "ok"}, link_overrides=[override])
    assert _statuses(report) == {"Invite": "replaced", "Join": "covered"}


def test_link_queries_never_leak_invitations_or_signed_grants():
    [link] = _links(
        '<a href="https://app.other.com/join?code=Xy7Qp&invite_id=Zz9&t=a1B2c3D4e5F6g7H8i9J0k1L2m3&lang=en">Join</a>'
    )
    for grant in ("Xy7Qp", "Zz9", "a1B2c3D4e5F6g7H8i9J0k1L2m3"):
        assert grant not in json.dumps(link)
    assert "lang=en" in link["url"]


def test_link_to_the_wrong_route_fails_even_when_the_right_route_is_served():
    report = _report(
        ABOUT_LINK,
        {"/": '<a href="/apps-dev/example-clone/contact">About</a>', "/about": "ok", "/contact": "ok"},
    )
    assert _statuses(report) == {"About": "missing"}
    assert "/contact" in report["links"]["items"][0]["detail"]


@pytest.mark.parametrize(
    ("original", "clone", "passed"),
    [
        ("/search?q=cats&p=1", "/search?p=1&q=cats", True),
        ("/search?q=cats", "/search?q=dogs", False),
        ("/search?q=cats", "/search", False),
        ("/search#team", "/search#team", True),
        ("/search#team", "/search#jobs", False),
    ],
)
def test_same_origin_query_and_fragment_must_match(original: str, clone: str, passed: bool):
    sections = '<h2 id="team">Team</h2><h2 id="jobs">Jobs</h2>'
    report = _report(
        f'<a href="{original}">Find</a>',
        {"/": f'<a href="/apps-dev/example-clone{clone}">Find</a>', "/search": sections},
    )
    assert report["summary"]["passed"] is passed


def test_in_app_replacement_must_be_opened_and_served():
    overrides = [{"target": IANA, "replacement": "/info#more", "reason": "r", "approved_by": "yan"}]
    spec = build_clone_spec([_capture({SOURCE: ORIGINAL_HTML})])
    assert _static_preview_routes(spec, link_overrides=overrides) == ["/info"]

    home = {"/": '<a href="/apps-dev/example-clone/info#more">Learn more</a>'}
    info = '<h2 id="more">More</h2>'
    served = _report(ORIGINAL_HTML, {**home, "/info": info}, link_overrides=overrides)
    assert _statuses(served) == {"Learn more": "replaced"}
    for pages, statuses in ((home, None), ({**home, "/info": "no section"}, None), ({**home, "/info": "404"}, {f"{DEV}/info": 404})):
        report = _report(ORIGINAL_HTML, pages, statuses=statuses, link_overrides=overrides)
        assert report["summary"]["passed"] is False


@pytest.mark.parametrize("order", [("/issues/1", "/issues/2"), ("/issues/2", "/issues/1")])
def test_route_health_does_not_depend_on_visit_order(order: tuple[str, str]):
    report = _report(
        '<a href="/issues/1">Bug</a>',
        {"/": '<a href="/apps-dev/example-clone/issues/1">Bug</a>', **{path: "page" for path in order}},
        statuses={f"{DEV}/issues/2": 404},
    )
    assert report["summary"]["passed"] is True


@pytest.mark.parametrize("statuses", [(500, 200), (200, 500)])
def test_a_later_successful_capture_clears_a_failed_page(statuses: tuple[int, int]):
    pages = {f"{DEV}/": '<a href="/apps-dev/example-clone/about">About</a>', f"{DEV}/about": "ok"}
    report = build_parity_report(
        build_clone_spec([_capture({SOURCE: ABOUT_LINK})]),
        [_capture(pages, statuses={f"{DEV}/about": status}) for status in statuses],
        slug="example-clone",
    )
    assert report["summary"]["passed"] is True


def test_numbered_pages_are_opened_after_fixed_pages_and_judged_by_exact_path():
    original = '<a href="/archive/2024">Archive</a>' + ABOUT_LINK
    assert _static_preview_routes(build_clone_spec([_capture({SOURCE: original})])) == ["/about", "/archive/2024"]

    def check(clone_path: str) -> bool:
        home = f'<a href="/apps-dev/example-clone{clone_path}">Archive</a>'
        report = _report(
            '<a href="/archive/2024">Archive</a>',
            {"/": home, "/archive/2024": "404"},
            statuses={f"{DEV}/archive/2024": 404},
        )
        return report["summary"]["passed"]

    assert check("/archive/2024") is False
    # The clone's own record has another id; the original's id failing says nothing about it.
    assert check("/archive/9") is True


def test_external_link_on_another_screen_does_not_cover_a_captured_screen():
    report = _report(ORIGINAL_HTML, {"/": "<p>none</p>", "/more": ORIGINAL_HTML})
    assert _statuses(report) == {"Learn more": "missing"}
    assert _report(ORIGINAL_HTML, {"/more": ORIGINAL_HTML})["links"]["failed_count"] == 0


def test_redirect_does_not_hide_the_final_error():
    capture = _capture({f"{DEV}/about": "404"}, statuses={f"{DEV}/about": 404})
    redirect = {"transaction_id": "r", "resource_type": "document", "url": {"url": f"{DEV}/about?x=1"}}
    capture["normalized_result"]["events"]["items"].append({**redirect, "kind": "response", "status": 307})
    [route] = build_clone_spec([capture])["routes"]
    assert list(route["page_status"].values()) == [404]


def test_section_link_to_another_page_needs_the_section():
    home = {"/": '<a href="/apps-dev/example-clone/about#team">Team</a>'}
    original = '<a href="/about#team">Team</a>'
    assert _report(original, {**home, "/about": '<h2 id="team">T</h2>'})["summary"]["passed"] is True
    assert _statuses(_report(original, {**home, "/about": "no section"})) == {"Team": "dead"}


@pytest.mark.parametrize(("code", "other"), [("US", "CA"), ("en", "fr"), ("en-GB", "en-US")])
def test_country_and_language_selectors_are_compared_not_redacted(code: str, other: str):
    original = f'<a href="https://shop.other.com/?code={code}">Shop</a>'
    assert _report(original, {"/": original})["summary"]["passed"] is True
    assert _report(original, {"/": original.replace(code, other)})["summary"]["passed"] is False


@pytest.mark.parametrize("query", ["invite=abc", "signature=xyz", "sig=ABC", "key=en-GB", "otp=abc", "code=abc"])
def test_short_grants_are_redacted(query: str):
    [link] = _links(f'<a href="https://other.com/x?{query}">x</a>')
    assert link["url"] == f"https://other.com/x?{query.split('=')[0]}=[REDACTED]"


def test_section_is_checked_on_the_page_with_the_same_query():
    def exists(pages: dict[str, str]) -> bool | None:
        spec = build_clone_spec([_capture({SOURCE: '<a href="/docs?tab=api#keys">Keys</a>', **pages})])
        [home] = [s for s in spec["screens"] if s["path"] == "/"]
        return home["nav_links"][0].get("target_exists")

    assert exists({f"{SOURCE}docs": "default tab"}) is None
    assert exists({f"{SOURCE}docs?tab=api": '<h2 id="keys">Keys</h2>'}) is True
    assert exists({f"{SOURCE}docs?tab=api": "none", f"{SOURCE}docs": '<h2 id="keys">Keys</h2>'}) is False


@pytest.mark.parametrize("page", ["", "/guide"])
def test_text_directive_is_not_part_of_the_section_id(page: str):
    section = '<h2 id="install">Install</h2>'
    link = f'<a href="{page}#install:~:text=Quick%20start">Install</a>'
    spec = build_clone_spec([_capture({SOURCE: link + ("" if page else section), f"{SOURCE}guide": section})])
    [home] = [s for s in spec["screens"] if s["path"] == "/"]
    assert home["nav_links"][0]["target_exists"] is True
    assert home["nav_links"][0]["url"].endswith("#install:~:text=Quick%20start")


def test_encoded_page_query_still_identifies_the_page():
    page = f"{SOURCE}search?q=C%2B%2B"
    [link] = _links('<a href="#s">Jump</a>', page)
    assert (link["kind"], link["target_exists"]) == ("fragment", False)

    spec = build_clone_spec([_capture({SOURCE: '<a href="/search?q=C%2B%2B#s">C++</a>', page: "no section"})])
    [home] = [s for s in spec["screens"] if s["path"] == "/"]
    assert home["nav_links"][0]["target_exists"] is False


def test_fragment_and_placeholder_originals():
    original = '<a href="#s">Jump</a><a href="#">Menu</a><h2 id="s">S</h2>'
    kept = _report(original, {"/": '<a href="#s">Jump</a><h2 id="s">S</h2>'})
    assert _statuses(kept) == {"Jump": "covered", "Menu": "no_target"}
    assert kept["summary"]["passed"] is True
    assert _report(original, {"/": '<a href="#s">Jump</a>'})["summary"]["passed"] is False


def test_preview_opens_unvisited_same_origin_links_only():
    spec = build_clone_spec([_capture({SOURCE: ABOUT_LINK + ORIGINAL_HTML})])
    assert _static_preview_routes(spec) == ["/about"]


def test_path_only_spec_loads_as_unknown_not_same_origin():
    old_spec = {
        "schema_version": "1.0",
        "routes": [{"path": "/", "provenance": "observed"}],
        "endpoints": [],
        "screens": [
            {
                "path": "/",
                "provenance": "observed",
                "nav_links": [{"label": "Learn more", "path": "/help/example-domains"}],
            }
        ],
    }
    assert "| unknown |" in render_clone_spec_markdown(old_spec)
    assert _static_preview_routes(old_spec) == []

    def check(html: str) -> dict:
        return build_parity_report(old_spec, [_capture({f"{DEV}/": html})], slug="example-clone")

    kept = check(f'<a href="{IANA}">Learn more</a>')
    assert _statuses(kept) == {"Learn more": "covered"} and kept["summary"]["passed"]
    assert check(ABOUT_HTML)["summary"]["passed"] is False
    elsewhere = check('<a href="https://other.example/">Learn more</a>')
    assert _statuses(elsewhere) == {"Learn more": "unverified"}
    assert any("re-run" in w for w in elsewhere["review_warnings"])


# ── Person-approved replacements ────────────────────────────────────────────


def _seed(home: Path) -> tuple[AppCloneStore, EvidenceStore, str]:
    store, ev_store = AppCloneStore(hermes_home=home), EvidenceStore(hermes_home=home)
    rec = store.create(
        requester="user_1",
        source_urls=[SOURCE],
        allowed_origins=["https://example.com"],
        permission_statement="I may copy this.",
    )
    ev_store.write_raw(rec.id, "scenario.evidence.json", json.dumps(_capture({SOURCE: ORIGINAL_HTML})))
    generate_spec_for_clone(rec.id, store=store, evidence_store=ev_store)
    return store, ev_store, rec.id


def _override_args(clone_id: str, **changes) -> argparse.Namespace:
    values = {
        "clone_id": clone_id,
        "target": IANA,
        "replacement": "#about",
        "reason": "Keep visitors on the page",
        "screen": None,
        "as_user": "yan",
        "json": True,
    }
    return argparse.Namespace(**{**values, **changes})


def test_approved_replacement_passes_with_note_end_to_end(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("hermes_cli.app_clone_cmd._agent_requester", lambda: None)
    store, ev_store, clone_id = _seed(tmp_path)

    def compare(html: str) -> dict:
        return compare_clone_to_app(
            "example-clone",
            clone_id=clone_id,
            clone_capture=_capture({f"{DEV}/": html}),
            store=store,
            evidence_store=ev_store,
        )["report"]

    assert compare(ABOUT_HTML)["summary"]["passed"] is False

    assert cmd_clone_link_override(_override_args(clone_id), store=store, evidence_store=ev_store) == 0
    approved = compare(ABOUT_HTML)
    assert _statuses(approved) == {"Learn more": "replaced"}
    assert approved["summary"]["passed"] is True
    assert any(w.startswith("[NOTE]") and "yan" in w and "Keep visitors" in w for w in approved["review_warnings"])

    # The approval covers a working #about link only, and leaving the original link ignores it.
    assert compare('<a href="#about">Learn more</a>')["summary"]["passed"] is False
    assert compare('<a href="#top">Learn more</a>')["summary"]["passed"] is False
    assert compare(ORIGINAL_HTML)["summary"]["passed"] is False

    spec = generate_spec_for_clone(clone_id, store=store, evidence_store=ev_store)["spec"]
    assert "| link to `#about` | Keep visitors on the page | yan |" in render_clone_spec_markdown(spec)


def test_replacement_declared_only_in_spec_is_not_an_approval():
    spec = build_clone_spec(
        [_capture({SOURCE: ORIGINAL_HTML})],
        link_overrides=[{"target": IANA, "replacement": "#about", "reason": "r", "approved_by": "coder"}],
    )
    report = build_parity_report(spec, [_capture({f"{DEV}/": ABOUT_HTML})], slug="example-clone")
    assert report["summary"]["passed"] is False


def test_link_override_refuses_agents_and_bad_input(tmp_path: Path, monkeypatch):
    store, ev_store, clone_id = _seed(tmp_path)

    def run(**changes):
        return cmd_clone_link_override(_override_args(clone_id, **changes), store=store, evidence_store=ev_store)

    monkeypatch.setattr("hermes_cli.app_clone_cmd._agent_requester", lambda: "yan")
    with pytest.raises(SystemExit, match="refused"):
        run()
    monkeypatch.setattr("hermes_cli.app_clone_cmd._agent_requester", lambda: None)
    for changes, message in (
        ({"target": "https://nowhere.example/"}, "No observed link"),
        ({"target": "/help/example-domains"}, "full URL"),
        ({"replacement": "#"}, "--replacement"),
        ({"replacement": "javascript:void(0)"}, "--replacement"),
        ({"reason": "  "}, "--reason"),
    ):
        with pytest.raises(SystemExit, match=message):
            run(**changes)
    assert not (store.get(clone_id).metadata or {}).get("link_overrides")


def test_clone_instructions_forbid_placeholder_anchors():
    from hermes_cli.project_templates import BUILTIN_TEMPLATES, CLONE_WEB_APP_TEMPLATE_SLUG

    [tmpl] = [t for t in BUILTIN_TEMPLATES if t["slug"] == CLONE_WEB_APP_TEMPLATE_SLUG]
    steps = {s["key"]: s["body"] for s in tmpl["method"]["playbook"]["steps"]}
    skill = Path(app_clone_links.__file__).parents[1] / "skills/software-development/clone-web-app/SKILL.md"
    for text in (steps["build-from-spec"], skill.read_text(encoding="utf-8")):
        assert "placeholder anchor" in text and "javascript:" in text
    assert "dead link" in steps["parity-check"]
