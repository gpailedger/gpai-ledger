"""The 28 Nov 2026 recovery: every cause of the 29 Sep - 28 Nov outage and of the
false "content changed" entries found with it, each pinned by a test.

- the Archive witness never produced a verdict: SPN2 archives only 200 answers
  unless capture_all is sent, and the job's own "error:not-found" was discarded;
- a confirmed absence spent a daily witness slot an unconfirmed one needed;
- the Commission's outage page, served at its template's address, was stored as
  a new version of the template;
- a Hugging Face Space's sidebar counters, and Bria's site menu, were read as
  edits to the summaries those pages carry;
- a PDF compared with the HTML page later served in its place was "changed";
- one Meta edition the registry lacked rendered nowhere and froze the site;
- Cohere's docs page moved its summary link off the pre-signed S3 form;
- Google renamed a summary inside its storage bucket, where the hunt never looked.
"""
import json
import sys
from pathlib import Path

import pytest

import capture as cap
from conftest import load_module, sha

ROOT = Path(__file__).resolve().parent.parent
rc_mod = load_module(str(ROOT / "crawler" / "run_capture.py"), "run_capture_recovery")
drift = load_module(str(ROOT / "crawler" / "analyze_drift.py"), "analyze_drift_recovery")
mh = load_module(str(ROOT / "crawler" / "meta_hub.py"), "meta_hub_recovery")
dt = load_module(str(ROOT / "crawler" / "derived_targets.py"), "derived_targets_recovery")
import site_hunt  # noqa: E402


def _meta(url, ctype="application/pdf", final=None):
    return {"url": url, "final_url": final or url, "status_code": 200,
            "content_type": ctype, "etag": None, "last_modified": None,
            "content_length": None, "fetched_at": "2026-11-28T00:00:00Z"}


def _events(root):
    return [json.loads(x) for x in (Path(root) / "events.jsonl").read_text(
        encoding="utf-8").splitlines()]


# --- the Archive witness ------------------------------------------------------

class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}
        self.history, self.url = [], ""

    def json(self):
        return self._body

    def close(self):
        pass


def test_a_witness_asks_spn2_to_archive_error_answers_and_not_to_reuse(monkeypatch):
    posted = []
    monkeypatch.setattr(cap.requests, "post",
                        lambda url, **k: posted.append(k["data"]) or _Resp(200, {}))
    cap._wayback_save_spn2("https://x/d.pdf", "LOW a:b", 10, capture_errors=True)
    cap._wayback_save_spn2("https://x/d.pdf", "LOW a:b", 10)
    assert posted[0]["capture_all"] == "1" and "if_not_archived_within" not in posted[0]
    assert "capture_all" not in posted[1] and posted[1]["if_not_archived_within"]


def test_the_witness_requests_error_capture(monkeypatch):
    seen = {}
    monkeypatch.setattr(cap, "wayback_save",
                        lambda url, **k: seen.update(k) or {"ok": False, "snapshot": None})
    cap.wayback_witness("https://x/d.pdf")
    assert seen == {"capture_errors": True}


def test_spn2s_not_found_verdict_is_an_independent_absence(monkeypatch):
    # 87 jobs in November 2026 ended this way and were read as inconclusive
    monkeypatch.setattr(cap, "wayback_save", lambda url, **k: {
        "ok": False, "status_code": 200, "spn_status": 200, "answered": True,
        "status_ext": "error:not-found", "job_id": "j1", "snapshot": None})
    w = cap.wayback_witness("https://x/d.pdf")
    assert (w["saw"], w["status"], w["spn_verdict"], w["spn_job"]) == (
        "absent", 404, "error:not-found", "j1")


@pytest.mark.parametrize("verdict", ["error:blocked-url", "error:service-unavailable",
                                     "error:too-many-daily-captures", None])
def test_any_other_spn2_verdict_stays_inconclusive_and_says_which(monkeypatch, verdict):
    monkeypatch.setattr(cap, "wayback_save", lambda url, **k: {
        "ok": False, "status_code": 200, "answered": True, "status_ext": verdict,
        "snapshot": None})
    w = cap.wayback_witness("https://x/d.pdf")
    assert w["saw"] == "inconclusive"
    assert w["reason"].startswith("spn-no-capture")
    if verdict:
        assert verdict in w["reason"]


def test_a_job_that_never_answered_is_not_read_as_not_found(monkeypatch):
    monkeypatch.setattr(cap, "wayback_save", lambda url, **k: {
        "ok": False, "status_ext": "error:not-found", "snapshot": None})   # no answered
    assert cap.wayback_witness("https://x/d.pdf")["saw"] == "inconclusive"


# --- the sweep ----------------------------------------------------------------

def _registry(tmp_path, url, sid="prov/model", **target):
    p = tmp_path / "sources.json"
    p.write_text(json.dumps({"sources": [{"id": sid, "provider": "Prov", "model": "Model",
                                          "targets": [{"kind": "provider-live", "url": url,
                                                       **target}]}]}), encoding="utf-8")
    return p


def _sweep(monkeypatch, reg, data_root, *extra):
    monkeypatch.setattr(sys, "argv", ["run_capture.py", "--registry", str(reg),
                                      "--data-root", str(data_root), "--no-ots",
                                      "--throttle", "0", *extra])
    return rc_mod.main()


def test_a_page_served_at_a_documents_address_is_not_a_version(tmp_path, monkeypatch):
    # 16 Sep 2026: the Commission's template URL redirected to sorry.ec.europa.eu
    url = "https://ec.example/redirection/document/1"
    reg, data = _registry(tmp_path, url), tmp_path / "data"
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (b"%PDF-1.4 the template", _meta(u)))
    assert _sweep(monkeypatch, reg, data, "--no-wayback") == 0
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (
        b"<html><body>We are sorry, the service is unavailable</body></html>",
        _meta(u, "text/html", final="https://sorry.ec.example/")))
    assert _sweep(monkeypatch, reg, data, "--no-wayback") == 1
    assert len(list((data / "captures").rglob("manifest.json"))) == 1
    e = _events(data)[-1]
    assert e["outcome"] == "error" and e["page_for_document"] is True
    assert e["final_url"] == "https://sorry.ec.example/" and e["sha256"]


def test_a_standing_confirmation_does_not_spend_a_daily_witness(tmp_path, monkeypatch):
    url = "https://ex.org/gone.pdf"
    reg, data = _registry(tmp_path, url), tmp_path / "data"
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (b"%PDF-1.4 doc", _meta(u)))
    _sweep(monkeypatch, reg, data, "--no-wayback")
    tslug = cap.target_slug("provider-live", url)
    with open(data / "events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"source": "prov/model", "target": tslug, "outcome": "error",
                             "absence": "confirmed", "confirmed_by": ["operator"],
                             "ts": "2026-11-27T10:00:00Z"}) + "\n")

    def gone(u, **k):
        raise cap.PermanentFetchError(f"HTTP 404 for {u}", status_code=404)
    monkeypatch.setattr(cap, "fetch", gone)
    monkeypatch.setattr(rc_mod, "RECHECK_DELAY", 0)
    monkeypatch.setattr(rc_mod, "witness_due", lambda u, now=None: False)
    monkeypatch.setattr(cap, "wayback_witness", lambda u: pytest.fail("witness spent"))
    assert _sweep(monkeypatch, reg, data) == 0          # known absence: green
    e = _events(data)[-1]
    assert (e["absence"], e["witness_skipped"]) == ("confirmed", "already-confirmed")


def test_a_standing_confirmation_is_re_witnessed_weekly():
    from datetime import datetime, timedelta, timezone
    days = [datetime(2026, 11, 23, tzinfo=timezone.utc) + timedelta(days=i) for i in range(7)]
    assert sum(rc_mod.witness_due("https://ex.org/gone.pdf", d) for d in days) == 1


# --- extraction: the document, not the page around it --------------------------

HF_WRAPPER = (b"<html><head><title>Smollm3 Eu Data Transparency - a Hugging Face Space "
              b"by hfmlsoc</title></head><body><header>Linked models 4 Qwen/Qwen3-32B "
              b"%s downloads %s likes</header><iframe src='https://x-y.hf.space/'></iframe>"
              b"</body></html>\n<!-- gpai-ledger:frame https://x-y.hf.space/?__theme=system -->\n"
              b"<html><body><h1>Public Summary of Training Content</h1>"
              b"<p>1. General information</p></body></html>")


def test_a_hugging_face_space_is_read_as_its_app_alone():
    a = cap.extract_html_text(HF_WRAPPER % (b"6.63M", b"1.36k"))
    b = cap.extract_html_text(HF_WRAPPER % (b"6.39M", b"1.37k"))
    assert a == b and "General information" in a and "Qwen" not in a


def test_a_space_without_its_app_frame_and_any_other_page_are_read_whole():
    no_frame = HF_WRAPPER.split(b"\n<!-- gpai-ledger:frame")[0] % (b"1", b"2")
    assert "Qwen" in cap.extract_html_text(no_frame)
    page = b"<html><head><title>Docs</title></head><body><header>Menu</header>x</body></html>"
    assert "Menu" in cap.extract_html_text(page)


INPAGE = (b"<html><body><header>Explore APIs</header><nav>Models Pricing</nav>"
          b"<main><h1>Public Summary of Training Content</h1>" + b"word " * 60 +
          b"</main><footer>Contact us</footer></body></html>")


def test_an_in_page_summary_is_read_without_the_sites_furniture():
    text, notes = cap.extract_text(INPAGE, ".html", inpage=True)
    assert "Explore" not in text and "Contact" not in text and "Public Summary" in text
    assert any("in-page summary" in n for n in notes)
    full, _ = cap.extract_text(INPAGE, ".html")
    assert "Explore APIs" in full                    # every other page is unchanged


def test_furniture_is_kept_when_the_page_keeps_its_content_in_it():
    page = (b"<html><body><header><h1>Summary</h1>" + b"word " * 80 +
            b"</header><p>tail</p></body></html>")
    assert "Summary" in cap.extract_html_text(page, page_chrome=False)


# --- the drift ledger ---------------------------------------------------------

def _vdiffs(monkeypatch, corpus):
    root = corpus.finish()
    monkeypatch.setattr(drift, "DATA", root)
    state = json.loads((root / "state.json").read_text(encoding="utf-8"))
    vd = {}
    drift.update_version_diffs(state, vd)
    return sorted(vd.values(), key=lambda r: r["to_dir"])


def test_a_page_served_in_place_of_a_pdf_is_not_a_content_change(corpus, monkeypatch):
    for ts, raw, ext, text in (
            ("20260811T110100Z", b"%PDF-1.4 template", ".pdf", "the official template " * 30),
            ("20260916T080439Z", b"<html>sorry</html>", ".html", "we are sorry the service"),
            ("20260916T093654Z", b"%PDF-1.4 template", ".pdf", "the official template " * 30)):
        corpus.add_capture(ts=ts, raw=raw, ext=ext, text=text, kind="regulatory")
    monkeypatch.setattr(drift, "reextract", lambda d: (drift.load_words(d), "stub"))
    a, b = _vdiffs(monkeypatch, corpus)
    assert a["verdict"] == b["verdict"] == "format-changed"
    assert a["rule"] == "identity-v5"
    assert b["same_method_pair"]["verdict"] == "identical-text"


def test_a_real_edit_across_a_format_flip_is_still_found(corpus, monkeypatch):
    for ts, raw, ext, text in (
            ("20260801T060000Z", b"%PDF-1.4 a", ".pdf", "alpha beta gamma " * 30),
            ("20260802T060000Z", b"<html>x</html>", ".html", "an outage page"),
            ("20260803T060000Z", b"%PDF-1.4 b", ".pdf", "alpha beta delta " * 30)):
        corpus.add_capture(ts=ts, raw=raw, ext=ext, text=text)
    monkeypatch.setattr(drift, "reextract", lambda d: (drift.load_words(d), "stub"))
    _, b = _vdiffs(monkeypatch, corpus)
    assert b["verdict"] == "changed" and b["compared_with"].endswith("20260801T060000Z")


def test_an_in_page_summary_is_re_extracted_without_its_furniture(corpus, monkeypatch):
    url = "https://bria.ai/eu-policy"                  # one of INPAGE_DOC_URLS
    for ts, cta in (("20261111T130403Z", b"Explore APIs"), ("20261112T140531Z", b"Contact us")):
        raw = INPAGE.replace(b"Explore APIs", cta)
        corpus.add_capture(ts=ts, raw=raw, ext=".html", url=url,
                           text=cap.extract_text(raw, ".html")[0])
    (rec,) = _vdiffs(monkeypatch, corpus)
    assert rec["verdict"] == "identical-text"


# --- the site -----------------------------------------------------------------

build = load_module(str(ROOT / "site" / "build.py"), "build_recovery")


def _entry(**kw):
    return {"iso": "2026-11-12", "date": "12 Nov 2026", "model": "M", "provider": "P",
            "link": "/l/", "prior_link": "/p/", "prior_date": "11 Nov 2026",
            "word_delta": 4, "ts": "20261112T000000Z", **kw}


def test_the_changes_page_makes_the_claim_the_feed_makes():
    html = build.render_changes_page([_entry(inpage=True), _entry()])
    assert "the page carrying this summary changed (4 word(s)" in html
    assert "P): content changed (4 word(s)" in html


def test_a_format_flip_is_explained_on_the_model_page():
    row = {"url": "https://ec.example/doc", "rendered": False, "stored_as": "raw.pdf",
           "txt_size": 9999, "sha": "a" * 64, "ts": "20260916T093654Z", "kind": "regulatory",
           "size": 1, "retired": None, "diff_verdict": "format-changed",
           "prior_text_sha": None, "text_sha": None, "prior_sha": None, "managed": None}
    html = build.version_row_html(row, set(), {"a" * 64: "20260916T093654Z"})
    assert "stored in a different format" in html


# --- the Meta hub -------------------------------------------------------------

ED_WONDER = (r'{"cdn_url":"https:\/\/scontent.xx.fbcdn.net\/v\/muse-wonder.pdf?sig=W",'
             r'"time_period":"2026 – Muse Wonder"}')


def test_an_edition_the_registry_lacks_is_registered_the_same_day(tmp_path, monkeypatch):
    reg = tmp_path / "sources.json"
    reg.write_text(json.dumps({"sources": [{"id": "meta/muse-spark", "status": "published"}],
                               "counts": {}}), encoding="utf-8")
    monkeypatch.setattr(mh, "REGISTRY_PATH", reg)
    monkeypatch.setattr(mh, "HUB_EDITIONS_PATH", tmp_path / "hub_editions.json")
    monkeypatch.setattr(mh, "DATA", tmp_path / "data")
    dom = ('{"static_report_series_title":"EU AI Act Transparency Reports","editions":['
           + ED_WONDER + "]}").encode()
    monkeypatch.setattr(cap, "fetch_rendered", lambda u, **k: (dom, {}))
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (b"%PDF-1.4 wonder", _meta(u)))
    monkeypatch.setattr(cap, "wayback_save", lambda u, **k: {"ok": False})
    monkeypatch.setattr(cap, "ots_stamp", lambda d: (b"OTS", {"ok": True}))
    assert mh.main() == 0
    editions = json.loads((tmp_path / "hub_editions.json").read_text(encoding="utf-8"))
    assert editions["meta/muse-wonder"]["edition"] == "2026 - Muse Wonder"
    sources = {s["id"]: s for s in json.loads(reg.read_text(encoding="utf-8"))["sources"]}
    assert sources["meta/muse-wonder"]["model"] == "Muse Wonder"
    outcomes = [e["outcome"] for e in _events(tmp_path / "data")]
    assert outcomes == ["registered-from-hub", "new"]
    assert (tmp_path / "data" / "captures" / "meta__muse-wonder").exists()


# --- Cohere's docs page -------------------------------------------------------

KEY = ("cohere.docs.buildwithfern.com/" + "4" * 64 +
       "/assets/documents/eu-ai-public-summary_command-a-plus-family_20260910.pdf")


def test_cohere_summary_is_mined_from_the_docs_sites_file_route(monkeypatch):
    html = f'<a href="/_fern-files/{KEY}">Download</a>'.encode()
    monkeypatch.setattr(cap, "fetch_rendered", lambda u, **k: (html, {}))
    calls = []
    monkeypatch.setattr(dt, "store_document", lambda *a, **k: calls.append(a) or "unchanged")
    assert dt.cohere(None) is True
    (_store, _sid, _prov, _model, fetch_url, stable, _note), = calls
    assert fetch_url == "https://docs.cohere.com/_fern-files/" + KEY
    # the chain stays keyed on the bucket object it has always been keyed on
    assert stable == "https://fdr-prod-docs-files-public.s3.us-east-1.amazonaws.com/" + KEY


def test_the_file_route_never_takes_its_host_from_the_page(monkeypatch):
    html = f'<a href="https://evil.example/_fern-files/{KEY}">x</a>'.encode()
    monkeypatch.setattr(cap, "fetch_rendered", lambda u, **k: (html, {}))
    calls = []
    monkeypatch.setattr(dt, "store_document", lambda *a, **k: calls.append(a) or "new")
    dt.cohere(None)
    assert calls[0][4].startswith("https://docs.cohere.com/")


# --- the hunt: a file renamed inside its own bucket -----------------------------

LISTING = ("<ListBucketResult><IsTruncated>false</IsTruncated>"
           "<Contents><Key>report-downloads/pdf-report-ii_Gemini_3_2026-7-2_en_v1.pdf</Key>"
           "<Size>95225</Size></Contents>"
           "<Contents><Key>report-downloads/other report.pdf</Key><Size>95225</Size></Contents>"
           "<Contents><Key>report-downloads/unrelated.pdf</Key><Size>11</Size></Contents>"
           "</ListBucketResult>")


def test_the_hunt_lists_only_the_dead_files_own_bucket_prefix(monkeypatch):
    asked = []

    class R:
        status_code, text = 200, LISTING
    monkeypatch.setattr(cap, "guarded_request", lambda m, u, **k: asked.append(u) or R())
    dead = ("https://storage.googleapis.com/transparencyreport/report-downloads/"
            "pdf-report-ii_2026-7-2_en_v1.pdf")
    out = site_hunt.bucket_candidates(dead, {95225})
    assert asked == ["https://storage.googleapis.com/transparencyreport?prefix=report-downloads/"]
    assert out == [
        "https://storage.googleapis.com/transparencyreport/report-downloads/"
        "pdf-report-ii_Gemini_3_2026-7-2_en_v1.pdf",
        "https://storage.googleapis.com/transparencyreport/report-downloads/other%20report.pdf"]


def test_the_bucket_rung_ignores_addresses_that_are_not_an_object_store(monkeypatch):
    monkeypatch.setattr(cap, "guarded_request", lambda *a, **k: pytest.fail("requested"))
    assert site_hunt.bucket_candidates("https://microsoft.ai/pdf/x.pdf", {1}) == []
    assert site_hunt.bucket_candidates(
        "https://storage.googleapis.com/b/k.pdf", set()) == []


def test_sha_helper_is_the_one_the_corpus_uses():
    assert sha(b"x") == cap.sha256_hex(b"x")


def test_a_model_that_left_aials_registry_is_not_shown_as_their_current_listing():
    src = {"id": "p/m", "provider": "P", "model": "M", "status": "published",
           "targets": [{"kind": "provider-live", "url": "https://p.example/s.pdf"}],
           "aial": {"eval_page": "https://aial.example/evals/m/", "left_registry": "2026-11-28",
                    "public_summary_date": "2026-08-01", "model_publication_date": ""}}
    body, _title = build.render_model_page(src, [], {})
    assert "no longer lists this model (noticed 2026-11-28)" in body
    assert "https://aial.example/evals/m/" not in body


def test_plain_text_suffixes_are_one_format(corpus, monkeypatch):
    # AIAL's evaluations were stored as .txt in August 2026 and as .yaml since: a
    # one-word edit between them is an edit, not a change of format
    for ts, ext, text in (("20260829T143404Z", ".txt", "score: 3 notes"),
                          ("20261117T152829Z", ".yaml", "score: 4 notes")):
        corpus.add_capture(ts=ts, raw=text.encode(), ext=ext, text=text, kind="aial-eval")
    monkeypatch.setattr(drift, "reextract", lambda d: (drift.load_words(d), "stub"))
    (rec,) = _vdiffs(monkeypatch, corpus)
    assert rec["verdict"] == "changed"


def test_a_code_of_practice_document_is_not_announced_as_the_summary():
    # Apertus 1.5's CoP document changed on 7 Oct 2026; the feed said "content
    # changed" under a heading about summaries
    html = build.render_changes_page([_entry(kind="cop-doc")])
    assert "Code of Practice document changed (related to, but not, the training-data summary)" in html
    assert "content changed" not in html.split("</p>", 1)[1]


def test_a_removal_banner_says_since_when_the_document_was_not_served(monkeypatch):
    monkeypatch.setattr(build, "GONE_TARGETS", {})
    monkeypatch.setattr(build, "_STREAK_START", {})
    key = {"source": "m/x", "target": "provider-live-1", "url": "https://m.example/x.pdf",
           "kind": "provider-live"}
    for ts, absence, by in (("2026-11-11T13:14:46Z", "unconfirmed", []),
                            ("2026-11-12T14:00:00Z", "persistent", []),
                            ("2026-11-28T17:42:57Z", "confirmed", ["operator"])):
        build._track_absence({**key, "outcome": "error", "absence": absence,
                              "confirmed_by": by, "ts": ts}, "m/x")
    (note,) = build.gone_notes("m/x")
    assert "It has not served the document since 11 Nov 2026. Confirmed on 28 Nov 2026" in note


def test_a_deliberately_retired_model_whose_file_is_gone_is_marked_as_left(tmp_path, monkeypatch):
    import build_registry as br
    out = tmp_path / "sources.json"
    repo = tmp_path / "aial"
    (repo / "evals").mkdir(parents=True)
    (repo / "evals" / "gone.yaml").write_text("model_name: gone\norganization: T\n",
                                              encoding="utf-8")
    (repo / "evals" / "kept.yaml").write_text("model_name: kept\norganization: T\n",
                                              encoding="utf-8")
    br.main(str(repo), out_path=out)
    (repo / "evals" / "gone.yaml").unlink()
    monkeypatch.setattr(br, "RETIRED_SOURCE_IDS", {"t/gone": "retired 2026-09-29: removed"})
    br.main(str(repo), out_path=out)
    gone = {s["id"]: s for s in json.loads(out.read_text(encoding="utf-8"))["sources"]}["t/gone"]
    assert gone["retired"] == "retired 2026-09-29: removed" and gone["aial"]["left_registry"]


def test_a_recapture_with_identical_text_is_not_a_new_document_version():
    # SmolLM3: 64 captures whose stored text hashes differ (Hugging Face's counters)
    # and whose summary text the ledger finds identical in every pair
    def row(ts, text_sha, verdict):
        return {"ts": ts, "kind": "provider-live", "tslug": "provider-live-1",
                "url": "https://hf.example/space", "stored_as": "raw.html", "sha": ts,
                "text_sha": text_sha, "retired": None, "managed": None,
                "diff_verdict": verdict}
    rows = [row("20260811T000000Z", "a", None), row("20260812T000000Z", "b", "method-changed"),
            row("20260813T000000Z", "c", "identical-text"), row("20260814T000000Z", "d", "changed"),
            row("20260815T000000Z", "e", "identical-text")]
    assert build.distinct_documents(rows, {"https://hf.example/space"}) == 2


# --- deleting the junk: noise judged as the change ledger judges it -------------

PC = load_module(str(ROOT / "crawler" / "prune_capture.py"), "prune_capture_recovery")
HF_URL = "https://huggingface.co/spaces/hfmlsoc/smollm3-eu-data-transparency"


def _prune(monkeypatch, root, ts):
    monkeypatch.setattr(PC, "DATA", root)
    monkeypatch.setattr(sys, "argv", ["prune_capture.py", "prov/model",
                                      "provider-live-aaaa1111", ts, "--reason", "r"])
    return PC.main()


def test_a_recapture_differing_only_in_the_page_around_the_document_is_noise(
        corpus, monkeypatch):
    # stored extracts carried Hugging Face's counters, so they differ; the
    # document - the Space's app - is identical
    for ts, counters in (("20261127T155145Z", (b"6.63M", b"1.36k")),
                         ("20261128T144841Z", (b"6.39M", b"1.37k"))):
        raw = HF_WRAPPER % counters
        corpus.add_capture(ts=ts, raw=raw, ext=".html", url=HF_URL,
                           text="stored with counters " + counters[0].decode())
    root = corpus.finish()
    assert _prune(monkeypatch, root, "20261128T144841Z") == 0
    e = [json.loads(x) for x in (root / "events.jsonl").read_text(
        encoding="utf-8").splitlines()][-1]
    assert e["outcome"] == "pruned-noise"
    assert e["noise_basis"] == "re-extracted from the stored bytes with the current extractor"
    assert e["same_content_as"].endswith("20261127T155145Z")


def test_a_recapture_whose_document_changed_is_never_noise(corpus, monkeypatch):
    for ts, app in (("20261127T155145Z", b"1. General information"),
                    ("20261128T144841Z", b"1. General information, revised")):
        raw = (HF_WRAPPER % (b"1", b"2")).replace(b"<p>1. General information</p>",
                                                  b"<p>" + app + b"</p>")
        corpus.add_capture(ts=ts, raw=raw, ext=".html", url=HF_URL, text=app.decode())
    root = corpus.finish()
    assert _prune(monkeypatch, root, "20261128T144841Z") == 1


def test_the_ledger_forgets_only_pairs_whose_capture_was_pruned(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "captures" / "kept").mkdir(parents=True)
    (data / "captures" / "unlisted-but-on-disk").mkdir(parents=True)
    monkeypatch.setattr(drift, "DATA", data)
    state = {"s::t": {"versions": [{"dir": "captures/kept"},
                                   {"dir": "captures/listed-not-on-disk"}]}}
    vd = {"pruned": {"from_dir": "captures/kept", "to_dir": "captures/gone"},
          "checkout": {"from_dir": "captures/kept", "to_dir": "captures/listed-not-on-disk"},
          "disk": {"from_dir": "captures/kept", "to_dir": "captures/unlisted-but-on-disk"}}
    assert drift.drop_pruned_pairs(state, vd) == 1
    assert set(vd) == {"checkout", "disk"}


def test_an_extractor_change_does_not_mint_a_version_of_an_unchanged_page(
        tmp_path, monkeypatch):
    # the last version was stored by an older extractor that read the whole page;
    # today's reads the Space's app only. Same document: no new version.
    from bs4 import BeautifulSoup
    reg, data = _registry(tmp_path, HF_URL), tmp_path / "data"
    real_extract = cap.extract_text
    monkeypatch.setattr(cap, "extract_text", lambda raw, ext, **k: (
        BeautifulSoup(raw, "html.parser").get_text("\n"), []))
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (HF_WRAPPER % (b"6.63M", b"1.36k"),
                                                      _meta(u, "text/html")))
    assert _sweep(monkeypatch, reg, data, "--no-wayback") == 0
    monkeypatch.setattr(cap, "extract_text", real_extract)
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (HF_WRAPPER % (b"6.39M", b"1.37k"),
                                                      _meta(u, "text/html")))
    assert _sweep(monkeypatch, reg, data, "--no-wayback") == 0
    assert len(list((data / "captures").rglob("manifest.json"))) == 1
    e = _events(data)[-1]
    assert e["outcome"] == "unchanged-content" and "re-extracted" in e["matched_via"]


def test_a_meta_reupload_read_differently_by_a_newer_extractor_is_not_a_version(
        tmp_path, monkeypatch):
    # 28 Nov 2026: Muse Ember re-uploaded with new bytes; its text, read by pypdf
    # 6.21.4 against a stored extract from 6.16.1, looked different and minted a
    # version whose content was identical
    reg = tmp_path / "sources.json"
    reg.write_text(json.dumps({"sources": [{"id": "meta/muse-wonder", "status": "published"}],
                               "counts": {}}), encoding="utf-8")
    monkeypatch.setattr(mh, "REGISTRY_PATH", reg)
    monkeypatch.setattr(mh, "HUB_EDITIONS_PATH", tmp_path / "hub_editions.json")
    monkeypatch.setattr(mh, "DATA", tmp_path / "data")
    dom = ('{"static_report_series_title":"EU AI Act Transparency Reports","editions":['
           + ED_WONDER + "]}").encode()
    monkeypatch.setattr(cap, "fetch_rendered", lambda u, **k: (dom, {}))
    monkeypatch.setattr(cap, "wayback_save", lambda u, **k: {"ok": False})
    monkeypatch.setattr(cap, "ots_stamp", lambda d: (b"OTS", {"ok": True}))
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (b"%PDF-1.4 upload one", _meta(u)))
    monkeypatch.setattr(cap, "extract_text", lambda raw, ext, **k: ("the websites content", []))
    assert mh.main() == 0
    monkeypatch.setattr(cap, "fetch", lambda u, **k: (b"%PDF-1.4 upload two", _meta(u)))
    monkeypatch.setattr(cap, "extract_text", lambda raw, ext, **k: ("the websit es content", []))
    assert mh.main() == 0
    assert len(list((tmp_path / "data" / "captures").rglob("manifest.json"))) == 1
    e = _events(tmp_path / "data")[-1]
    assert e["outcome"] == "unchanged-content" and "re-extracted" in e["matched_via"]


# --- a page served in place of the document -------------------------------------

def _ec_corpus(corpus, later_pdf=True, rendered=False):
    url = "https://ec.example/redirection/document/1"
    corpus.add_capture(ts="20260811T110100Z", raw=b"%PDF-1.4 template", text="template " * 40,
                       url=url, kind="regulatory")
    extra = {"http": {"url": url, "final_url": "https://sorry.ec.example/", "status_code": 200,
                      "content_type": "text/html", "etag": None, "last_modified": None,
                      "content_length": None, "fetched_at": "2026-09-16T08:04:39Z",
                      "rendered": rendered}}
    corpus.add_capture(ts="20260916T080439Z", raw=b"<html>We are sorry</html>", ext=".html",
                       text="We are sorry", url=url, kind="regulatory", extra_manifest=extra)
    if later_pdf:
        corpus.add_capture(ts="20260916T093654Z", raw=b"%PDF-1.4 template",
                           text="template " * 40, url=url, kind="regulatory")
    return corpus.finish()


def test_an_outage_page_between_two_captures_of_the_document_is_pruned_as_not_it(
        corpus, monkeypatch):
    root = _ec_corpus(corpus)
    assert _prune(monkeypatch, root, "20260916T080439Z") == 0
    e = [json.loads(x) for x in (root / "events.jsonl").read_text(
        encoding="utf-8").splitlines()][-1]
    assert e["outcome"] == "pruned-substitute"
    assert (e["served_at"], e["final_url"]) == ("https://ec.example/redirection/document/1",
                                                "https://sorry.ec.example/")
    assert [d.rsplit("/", 1)[-1] for d in e["between"]] == ["20260811T110100Z",
                                                           "20260916T093654Z"]
    # and the re-capture that followed is then plain noise against the original
    assert _prune(monkeypatch, root, "20260916T093654Z") == 0


def test_a_page_that_replaced_the_document_for_good_is_not_a_substitute(corpus, monkeypatch):
    # no later capture of the document: the page may be what the address now is
    root = _ec_corpus(corpus, later_pdf=False)
    assert _prune(monkeypatch, root, "20260916T080439Z") == 1


def test_a_rendered_capture_is_never_a_substitute(corpus, monkeypatch):
    root = _ec_corpus(corpus, rendered=True)
    assert _prune(monkeypatch, root, "20260916T080439Z") == 1


def test_the_verifier_accepts_a_substitute_prune(corpus, monkeypatch):
    vc = load_module(str(ROOT / "crawler" / "verify_corpus.py"), "verify_corpus_recovery")
    root = _ec_corpus(corpus)
    assert _prune(monkeypatch, root, "20260916T080439Z") == 0
    vc.FAILS.clear()
    vc.verify(root)
    # its 'new' event points at a directory that is gone: covered by the prune
    assert not [m for c, _d, m in vc.FAILS if c == "C4"], vc.FAILS
