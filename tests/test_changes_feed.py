"""The changes feed lists three kinds of event (29 Nov 2026).

Until then it listed one: a new version at an address already tracked. Its
readers were never told that four summaries stopped resolving in November 2026,
nor that a model's summary had been captured for the first time, and each time
Anthropic's trust-center bundle gained a summary the feed said its content had
changed by a thousand-odd words. Each rule is pinned here: when a first capture
is news, what confirms an absence and what ends one, and how a bundle names
what changed.
"""
import html
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import capture as cap
from conftest import load_module, sha

ROOT = Path(__file__).resolve().parent.parent
build = load_module(str(ROOT / "site" / "build.py"), "build_feed")

ATOM = {"a": "http://www.w3.org/2005/Atom"}


def _text(fragment: str) -> str:
    """What a reader sees: tags dropped, entities decoded."""
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


# --- absences: what confirms one, what ends one --------------------------------

TARGET = {"source": "m/x", "target": "provider-live-1",
          "url": "https://m.example/x.pdf", "kind": "provider-live"}


def ev(ts, outcome, absence=None, by=None, **kw):
    e = dict(TARGET, ts=ts, outcome=outcome, **kw)
    if absence:
        e["absence"] = absence
    if by is not None:
        e["confirmed_by"] = by
    return e


def _episodes(tmp_path, monkeypatch, events):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "events.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    monkeypatch.setattr(build, "DATA", data)
    monkeypatch.setattr(build, "ROOT", tmp_path)       # no registry: nothing narrowed
    for name in ("GONE_TARGETS", "_STREAK_START", "PRUNED_EVENTS"):
        monkeypatch.setattr(build, name, {})
    monkeypatch.setattr(build, "REPACKED_SHAS", set())
    build.last_checked_map()
    return list(build.ABSENCE_EPISODES)


SRC = {"id": "m/x", "provider": "M", "model": "X", "status": "published"}


def test_an_absence_is_dated_from_the_last_sighting_to_the_confirmation(tmp_path, monkeypatch):
    # Microsoft's MAI cards: served on 10 Nov 2026, 404 from 11 Nov, confirmed
    # from a second network on 28 Nov and by the Archive the day after
    (ep,) = _episodes(tmp_path, monkeypatch, [
        ev("2026-11-10T08:00:00Z", "unchanged"),
        ev("2026-11-11T08:00:00Z", "error", "unconfirmed"),
        ev("2026-11-12T08:00:00Z", "error", "persistent"),
        ev("2026-11-28T17:42:57Z", "error", "confirmed", ["operator"]),
        ev("2026-11-29T08:00:00Z", "error", "confirmed", ["operator", "witness"]),
    ])
    assert ep["confirmed"] == "2026-11-28T17:42:57Z" and not ep.get("ended")
    entry = build.absence_entry(SRC, ep, "/ledger/m/x/")
    assert entry["type"] == "gone" and entry["date"] == "28 Nov 2026"
    assert entry["what"] == "the provider's copy of its summary no longer resolves"
    assert ("It was last seen live on 10 Nov 2026 and has not been served since "
            "11 Nov 2026. Confirmed on 28 Nov 2026, corroborated by an independent "
            "Internet Archive capture and from a second, unrelated network.") in entry["detail"]
    assert entry["atom_id"] == "/ledger/m/x/#absence-provider-live-1-20261128T174257Z"


def test_an_absence_that_ended_stays_listed_with_the_day_it_came_back(tmp_path, monkeypatch):
    # Bielik, 22-23 Aug 2026: 404 overnight, confirmed from a second network at
    # 09:13, served again six minutes later
    (ep,) = _episodes(tmp_path, monkeypatch, [
        ev("2026-08-22T16:17:06Z", "unchanged"),
        ev("2026-08-22T23:45:08Z", "error", "unconfirmed"),
        ev("2026-08-23T07:29:16Z", "error", "confirmed", ["consecutive-days"]),
        ev("2026-08-23T09:13:29Z", "error", "confirmed", ["operator"]),
        ev("2026-08-23T09:19:38Z", "unchanged"),
    ])
    # the runner's own second day of 404s never confirmed anything
    assert ep["confirmed"] == "2026-08-23T09:13:29Z" and ep["by"] == ["operator"]
    entry = build.absence_entry(SRC, ep, "/ledger/m/x/")
    assert entry["type"] == "back"
    assert entry["detail"] == (
        "It stopped resolving on 22 Aug 2026. Confirmed on 23 Aug 2026, checked from "
        "a second, unrelated network as well as this project's daily runner. It "
        "resolved again on 23 Aug 2026, serving the version already archived here.")
    assert entry["atom_updated"] == "2026-08-23T09:19:38Z"


def test_the_runners_own_consecutive_days_never_confirm_an_absence(tmp_path, monkeypatch):
    # MAI-Image-2 on 23 Aug 2026: "confirmed" by two days of the runner's 404s,
    # live from a second network the same morning
    assert _episodes(tmp_path, monkeypatch, [
        ev("2026-08-22T08:00:00Z", "unchanged"),
        ev("2026-08-22T23:00:00Z", "error", "unconfirmed"),
        ev("2026-08-23T07:00:00Z", "error", "confirmed", ["consecutive-days"]),
        ev("2026-08-23T09:00:00Z", "unchanged"),
    ]) == []


def test_a_sighting_of_the_document_alive_voids_the_episode(tmp_path, monkeypatch):
    for sighting in (ev("2026-11-03T08:00:00Z", "error", "contradicted", []),
                     ev("2026-11-03T08:00:00Z", "live-attested")):
        assert _episodes(tmp_path / sighting["outcome"], monkeypatch, [
            ev("2026-11-01T08:00:00Z", "unchanged"),
            ev("2026-11-02T08:00:00Z", "error", "unconfirmed"),
            ev("2026-11-02T09:00:00Z", "error", "confirmed", ["witness"]),
            sighting,
        ]) == [], sighting["outcome"]


def test_only_the_providers_own_copy_is_announced_as_gone(tmp_path, monkeypatch):
    mirror = {"kind": "aial-archive", "target": "aial-archive-1"}
    assert _episodes(tmp_path, monkeypatch, [
        ev("2026-11-01T08:00:00Z", "unchanged", **mirror),
        ev("2026-11-02T08:00:00Z", "error", "confirmed", ["operator"], **mirror),
    ]) == []


def test_an_address_a_relocation_replaced_is_reported_as_moved():
    old, new = "https://m.example/x.pdf", "https://m.example/x.PDF"
    ep = {"source": "m/x", "target": "provider-live-1", "kind": "provider-live",
          "url": old, "since": "2026-11-11T08:00:00Z", "last_seen": "2026-11-10T08:00:00Z",
          "confirmed": "2026-11-14T08:00:00Z", "by": ["witness"]}
    slug = cap.target_slug("provider-live", new)
    relocations = {"m/x": [{"kind": "provider-live", "url": new, "replaces": old}]}

    def state(first):
        return {f"m/x::{slug}": {"versions": [
            {"dir": f"captures/m__x/{slug}/{first}", "sha256": "1" * 64}]}}

    (entry,) = build.absence_entries([SRC], [ep], relocations, state("20261116T162000Z"))
    assert entry["type"] == "back"
    assert "It resolved again on 16 Nov 2026, at a new address" in entry["detail"]
    # captured at the new address before the old one was confirmed gone: the
    # summary never stopped being served, so there is nothing to announce
    assert build.absence_entries([SRC], [ep], relocations, state("20261112T080000Z")) == []


# --- bundles: name the files ----------------------------------------------------

def _members(**files):
    return [{"inner_file": name, "inner_sha256": digest} for name, digest in files.items()]


def test_a_bundle_diff_names_every_kind_of_member_change():
    before = _members(**{"A.pdf": "a" * 64, "B.pdf": "b" * 64, "C.pdf": "c" * 64})
    after = _members(**{"A.pdf": "1" * 64, "B2.pdf": "b" * 64, "D.pdf": "d" * 64})
    assert build.bundle_member_diff(before, after) == {
        "added": ["D.pdf"], "removed": ["C.pdf"], "changed": ["A.pdf"],
        "renamed": [("B.pdf", "B2.pdf")]}


def test_a_bundle_that_gained_a_summary_says_so_and_no_more():
    diff = build.bundle_member_diff(
        _members(**{"Claude Haiku 5.5 Training Data Summary.pdf": "a" * 64}),
        _members(**{"Claude Haiku 5.5 Training Data Summary.pdf": "a" * 64,
                    "Claude Fable 5.2 Training Data Summary.pdf": "b" * 64}))
    assert build.bundle_change_text(diff) == (
        "“Claude Fable 5.2 Training Data Summary.pdf” was added to the bundle",
        "; the files already in it are unchanged, byte for byte")


# --- first captures: when one is news ------------------------------------------

def _first(sid, ts, kind="provider-live"):
    return {"ts": ts, "sid": sid, "kind": kind, "link": f"/ledger/{sid}/v/{ts}/"}


def test_a_first_capture_is_dated_by_the_earliest_copy_wherever_it_is_filed():
    pub = lambda sid, **kw: {"id": sid, "provider": "P", "model": sid.upper(),  # noqa: E731
                             "status": "published", **kw}
    sources = [pub("p/base"), pub("p/new"), pub("p/tracked"), pub("p/bundled"),
               pub("p/dup"), pub("p/orphan"), dict(pub("p/missing"), status="missing"),
               {"id": "w/tracker", "provider": "AIAL", "model": "Tracker", "status": "watch"}]
    own = {"p/base": _first("p/base", "20260811T100000Z"),
           "p/new": _first("p/new", "20260920T100000Z"),
           "p/tracked": _first("p/tracked", "20261128T100000Z"),
           "p/bundled": _first("p/bundled", "20261128T100000Z", "aial-archive"),
           "p/dup": _first("p/dup", "20261001T100000Z"),
           "p/orphan": _first("p/orphan", "20261005T100000Z"),
           "p/missing": _first("p/missing", "20261005T100000Z")}
    shas = {sid: {sid} for sid in own}            # one "digest" per model
    by_sha = {sid: f for sid, f in own.items()}
    by_sha["p/tracked"] = _first("w/tracker", "20261020T105420Z", "aial-archive")
    by_sha["p/dup"] = _first("p/new", "20260920T100000Z")
    by_sha["p/orphan"] = _first("left/registry", "20260901T100000Z")
    bundles = {"p/bundled": ("20261110T142204Z", "a/bundle")}
    entries = {e["model"]: e for e in build.first_capture_entries(
        sources, own, shas, bundles, by_sha, "20260811")}
    # the archive's first day is its starting point; a bundle's own entry and
    # another model's announced the bytes already; a missing model has none
    assert set(entries) == {"P/NEW", "P/TRACKED", "P/ORPHAN"}
    assert entries["P/NEW"]["date"] == "20 Sep 2026"
    tracked = entries["P/TRACKED"]
    assert tracked["date"] == "20 Oct 2026"
    assert tracked["link"] == "/ledger/w/tracker/v/20261020T105420Z/"
    assert tracked["what"] == ("first captured by this archive, from the AI "
                               "Accountability Lab's archived copy of the provider's document")
    assert ("That capture is filed under “Tracker”, which this archive watches; the "
            "model has had a page of its own since 28 Nov 2026.") in tracked["detail"]
    # filed under an id no page renders: the model's own capture is the link
    assert entries["P/ORPHAN"]["link"] == "/ledger/p/orphan/v/20261005T100000Z/"
    assert tracked["atom_id"] == "/ledger/p/tracked/#first-capture"


def test_a_first_capture_gives_aials_date_for_the_summary_when_it_has_one():
    src = {"id": "a/k", "provider": "Aleph Alpha", "model": "Kolibri-1",
           "status": "published", "aial": {"public_summary_date": "2026-10-03"}}
    entry = build.new_summary_entry(src, _first("a/k", "20261128T190617Z"))
    assert "The AI Accountability Lab's tracker dates the summary 3 Oct 2026." in entry["detail"]
    left = dict(src, aial={"public_summary_date": "2026-10-03", "left_registry": "2026-11-28"})
    assert "dates the summary" not in build.new_summary_entry(
        left, _first("a/k", "20261128T190617Z"))["detail"]


# --- the page and the feed ------------------------------------------------------

CHANGED = {"type": "changed", "iso": "2026-11-12T00:00:00Z", "ts": "20261112T000000Z",
           "date": "12 Nov 2026", "model": "M", "provider": "P",
           "what": "summary content changed vs the previous capture (4 word(s) differ "
                   "in the extracted text)",
           "word_delta": 4, "link": "/ledger/p/m/v/20261112T000000Z/",
           "prior_link": "/ledger/p/m/v/20261111T000000Z/", "prior_date": "11 Nov 2026"}


def test_the_page_labels_each_kind_of_event(monkeypatch):
    ep = {"source": "m/x", "target": "t", "kind": "provider-live", "url": "u",
          "since": "2026-11-11T08:00:00Z", "last_seen": "2026-11-10T08:00:00Z",
          "confirmed": "2026-11-28T17:42:57Z", "by": ["operator"]}
    new = build.new_summary_entry(SRC, _first("m/x", "20261013T132231Z"))
    page = build.render_changes_page(
        [build.absence_entry(SRC, ep, "/ledger/m/x/"), CHANGED, new], "20260811")
    seen = _text(page)
    assert "No longer resolves 28 Nov 2026 — X (M): the provider's copy of its summary no longer resolves." in seen
    assert ("Changed 12 Nov 2026 — M (P): content changed (4 word(s) differ in the "
            "extracted text) between the capture of 11 Nov 2026 and the capture of "
            "12 Nov 2026.") in seen
    assert "New summary 13 Oct 2026 — X (M): first captured by this archive, from the provider's own copy" in seen
    intro = page.split("<ul class='events'>", 1)[0]
    # the full-build tests read "content changed" anywhere on the page as an entry
    assert "content changed" not in intro
    assert "11 Aug 2026, are its starting point" in _text(intro)
    # lint L21: a page that says a summary no longer resolves must not also say
    # the provider "publishes a" summary
    assert "publishes a" not in page


def test_a_content_change_keeps_its_atom_identity(monkeypatch):
    # a reader subscribed before 29 Nov 2026 must not be shown old entries again
    monkeypatch.setattr(build, "SITE_URL", "https://ledger.example")
    e = ET.fromstring(build.atom_entry(CHANGED).replace(
        "<entry>", "<entry xmlns='http://www.w3.org/2005/Atom'>"))
    assert e.find("a:id", ATOM).text == "https://ledger.example/ledger/p/m/v/20261112T000000Z/"
    assert e.find("a:updated", ATOM).text == "2026-11-12T00:00:00Z"
    assert e.find("a:title", ATOM).text == f"M (P): {CHANGED['what']}"


# --- a full build ---------------------------------------------------------------

def _src(sid, status="published", targets=()):
    return {"id": sid, "provider": "Prov", "model": sid.split("/")[1].title(),
            "status": status, "targets": list(targets)}


def _url_target(kind, url):
    return {"kind": kind, "url": url}


def _build(tmp_path, monkeypatch, data_root, sources):
    root = tmp_path / "root"
    (root / "crawler").mkdir(parents=True)
    (root / "reports").mkdir()
    (root / "crawler" / "sources.json").write_text(
        json.dumps({"sources": sources}), encoding="utf-8")
    for name, val in (("ROOT", root), ("DATA", data_root),
                      ("DIST", root / "site" / "dist"), ("STATIC", root / "site" / "static")):
        monkeypatch.setattr(build, name, val)
    monkeypatch.setattr(build, "SITE_URL", "https://ledger.example")
    for name in ("GONE_TARGETS", "_STREAK_START", "PRUNED_EVENTS"):
        monkeypatch.setattr(build, name, {})
    assert build.main(generated="2026-11-29 00:00 UTC") == 0
    return root / "site" / "dist"


def test_a_full_build_lists_all_three_kinds_on_the_page_and_in_the_feed(corpus, tmp_path, monkeypatch):
    urls = {sid: f"https://example.org/{sid.split('/')[1]}.pdf"
            for sid in ("p/base", "p/later", "p/late2", "p/gone")}
    slug = {sid: cap.target_slug("provider-live", u) for sid, u in urls.items()}
    for sid, ts, raw in (("p/base", "20260811T100000Z", b"%PDF base"),
                         ("p/later", "20260920T100000Z", b"%PDF later"),
                         ("p/late2", "20261128T100000Z", b"%PDF late2"),
                         ("p/gone", "20260811T120000Z", b"%PDF gone")):
        corpus.add_capture(source_id=sid, tslug=slug[sid], ts=ts, raw=raw,
                           url=urls[sid], text=f"{sid} summary text")
    # AIAL's tracker carried late2's summary five weeks before the model was registered
    corpus.add_capture(source_id="w/tracker", tslug="aial-archive-t1", ts="20261020T100000Z",
                       raw=b"%PDF late2", kind="aial-archive",
                       url="https://tracker.example/archive/late2.pdf", text="late2 text")
    # a bundle that gained a summary; a model whose only copy is that file
    a, b = "A Training Data Summary.pdf", "B Training Data Summary.pdf"
    for ts, members, text in (("20260811T110000Z", {a: sha(b"%PDF A")}, "A text"),
                              ("20261110T100000Z", {a: sha(b"%PDF A"), b: sha(b"%PDF B")},
                               "A text B text")):
        corpus.add_capture(source_id="acme/bundle", tslug="provider-live-bundle", ts=ts,
                           raw=f"PK {ts}".encode(), ext=".zip", text=text,
                           url="https://acme.example/bundle.zip", managed="fixture",
                           extra_manifest={"extraction_notes": _members(**members)})
    corpus.add_capture(source_id="p/bmodel", tslug="aial-archive-b", ts="20261128T120000Z",
                       raw=b"%PDF B", kind="aial-archive",
                       url="https://aial.example/archive/B.pdf", text="B text")
    gone = {"source": "p/gone", "target": slug["p/gone"], "url": urls["p/gone"],
            "kind": "provider-live"}
    corpus.events += [
        dict(gone, ts="2026-11-10T08:00:00Z", outcome="unchanged"),
        dict(gone, ts="2026-11-11T08:00:00Z", outcome="error", absence="unconfirmed"),
        dict(gone, ts="2026-11-12T08:00:00Z", outcome="error", absence="persistent"),
        dict(gone, ts="2026-11-28T17:42:57Z", outcome="error", absence="confirmed",
             confirmed_by=["operator"]),
    ]
    data = corpus.finish()
    sources = [_src(sid, targets=[_url_target("provider-live", urls[sid])]) for sid in urls]
    sources += [_src("p/bmodel", targets=[_url_target("aial-archive",
                                                      "https://aial.example/archive/B.pdf")]),
                _src("w/tracker", "watch"), _src("acme/bundle", "watch")]
    dist = _build(tmp_path, monkeypatch, data, sources)

    page = (dist / "changes" / "index.html").read_text(encoding="utf-8")
    items = [_text(i) for i in page.split("<ul class='events'>", 1)[1]
             .split("</ul>", 1)[0].split("<li>")[1:]]
    assert [i.split(" — ", 1)[0] for i in items] == [
        "No longer resolves 28 Nov 2026", "New summary 10 Nov 2026",
        "New summary 20 Oct 2026", "New summary 20 Sep 2026"], items
    assert "Gone (Prov): the provider's copy of its summary no longer resolves" in items[0]
    assert "“B Training Data Summary.pdf” was added to the bundle" in items[1]
    assert "Late2 (Prov): first captured by this archive" in items[2]
    assert "/ledger/w/tracker/v/20261020T100000Z/" in page
    # the bundle announced B; base was there on day one
    assert "Bmodel" not in page and "Base (Prov)" not in page

    feed = ET.parse(dist / "changes" / "atom.xml").getroot().findall("a:entry", ATOM)
    assert [e.find("a:id", ATOM).text for e in feed] == [
        "https://ledger.example/ledger/p/gone/#absence-" + slug["p/gone"] + "-20261128T174257Z",
        "https://ledger.example/ledger/acme/bundle/v/20261110T100000Z/",
        "https://ledger.example/ledger/p/late2/#first-capture",
        "https://ledger.example/ledger/p/later/#first-capture"]
    assert feed[1].find("a:title", ATOM).text.startswith(
        "Bundle (Prov): new summary: “B Training Data Summary.pdf” was added")

    # the status table's column is the last CONTENT change: a first capture is not one
    status = (dist / "status" / "index.html").read_text(encoding="utf-8")
    later_row = status.split("href='/ledger/p/later/'", 1)[1].split("</tr>", 1)[0]
    assert "<td>—</td>" in later_row
