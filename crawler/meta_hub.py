"""Meta transparency-hub extractor: EU AI Act Transparency Reports series.

Meta serves Art. 53(1)(d) summaries through signed, expiring CDN URLs embedded in
the hub page's JSON payload (no stable document URLs exist). This module renders the
hub, isolates the "EU AI Act Transparency Reports" series, and captures each edition
keyed on its hub EDITION label (Meta content-addresses every upload, so the CDN
path rotates per re-issue), so signatures and re-uploads never mint versions but
text changes do.

An edition whose model the registry does not list is REGISTERED, not merely
captured: the hub labelling a document "2026 - Muse Wonder" in its EU AI Act series
is Meta attributing its own summary to that model. The edition is recorded in
crawler/hub_editions.json (which build_registry.py merges on every refresh) and the
source is added to sources.json at once, so the site shows it the same day. Until
13 Oct 2026 an unregistered edition was captured under an id no registry entry
carried; the site's lint refused to deploy a corpus with evidence that rendered
nowhere, and the site stayed frozen for seven weeks.

Run after the main sweep: python crawler/meta_hub.py
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import capture as cap

HUB = "https://transparency.meta.com/reports/regulatory-transparency-reports/"
SERIES = "EU AI Act Transparency Reports"
DATA = Path(__file__).resolve().parent.parent / "data"
REGISTRY_PATH = Path(__file__).parent / "sources.json"
HUB_EDITIONS_PATH = Path(__file__).parent / "hub_editions.json"


def _write_json(path: Path, obj, trailing_newline: bool) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False)
                   + ("\n" if trailing_newline else ""), encoding="utf-8")
    os.replace(tmp, path)


def last_text_now(store: cap.Store, source_id: str, tslug: str):
    """Canonical text hash of the edition's last stored version, re-extracted from
    its stored bytes by today's extractor; None when it cannot be read."""
    last = store.state.get(store.key(source_id, tslug), {}).get("last_capture")
    if not last:
        return None
    try:
        m = json.loads((DATA / last / "manifest.json").read_text(encoding="utf-8"))
        stored = str(m.get("stored_as") or "")
        raw = (DATA / last / stored).read_bytes()
    except (OSError, ValueError):
        return None
    if "." not in stored:
        return None
    ext = "." + stored.split(".", 1)[1]
    text, notes = cap.extract_text(raw, ext)
    if ext == ".zip":
        return cap.zip_content_key(notes)
    return cap.canonical_text_sha(text) if text else None


def register_edition(source_id: str, model: str, period: str, registry: dict) -> dict:
    """Record a hub edition the registry lacks and add its source to sources.json
    now, in the form build_registry.py rebuilds it in (build_registry.hub_source)."""
    import build_registry as br
    editions = br.load_hub_editions(HUB_EDITIONS_PATH)
    rec = editions.get(source_id) or {
        "provider": "Meta", "model": model, "series": SERIES, "edition": period,
        "first_seen": datetime.now(timezone.utc).date().isoformat()}
    editions[source_id] = rec
    _write_json(HUB_EDITIONS_PATH, dict(sorted(editions.items())), trailing_newline=True)
    if not any(s["id"] == source_id for s in registry["sources"]):
        registry["sources"].append(br.hub_source(source_id, rec))
        counts = {}
        for s in registry["sources"]:
            counts[s["status"]] = counts.get(s["status"], 0) + 1
        registry["counts"] = {**counts, "total": len(registry["sources"])}
        # the exact form build_registry writes, so the next refresh diffs cleanly
        _write_json(REGISTRY_PATH, registry, trailing_newline=False)
    return rec


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def hub_editions():
    dom, _ = cap.fetch_rendered(HUB)
    dom = dom.decode("utf-8", errors="replace")
    i = dom.find(f'"static_report_series_title":"{SERIES}"')
    if i == -1:
        raise SystemExit("EU AI Act series not found on hub page — layout changed?")
    j = dom.find('"static_report_series_title"', i + 10)
    seg = dom[i:j if j != -1 else i + 30000]
    # parse each edition object key-order-independently
    out = []
    for obj in re.findall(r'\{[^{}]*"cdn_url"[^{}]*\}', seg):
        um = re.search(r'"cdn_url":"(https:[^"]+)"', obj)
        pm = re.search(r'"time_period":"([^"]*)"', obj)
        if um and pm:
            period = pm.group(1).replace("\\u2013", "-").replace("–", "-").replace("—", "-")
            out.append({"url": um.group(1).replace("\\/", "/"), "period": period})
    if not out:
        raise SystemExit("EU AI Act series present but zero editions parsed — payload shape changed?")
    return out


def main() -> int:
    store = cap.Store(DATA)
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    registry_ids = {s["id"] for s in registry["sources"]}
    editions = hub_editions()
    print(f"{SERIES}: {len(editions)} editions on hub")
    changed = errors = 0
    for ed in editions:
        # stable identity = the hub EDITION ("2026 - Muse Spark"), not the CDN
        # path: Meta content-addresses every upload, so the path rotates on
        # each re-issue (21 Aug 2026: all three editions re-uploaded as V1.1/
        # V3.1 at new paths). Keying on the edition keeps one version chain
        # per document; the current path is recorded in the manifest notes.
        from urllib.parse import urlsplit
        path = urlsplit(ed["url"]).path
        model = re.sub(r"^\d{4}\s*-\s*", "", ed["period"])          # "2026 - Muse Spark" -> "Muse Spark"
        stable = f"meta-hub:{ed['period']}"
        source_id = f"meta/{slug(model)}"
        if source_id not in registry_ids:
            # the provider's own hub names the model: register it, so the capture
            # below has a page the day it is made (see the module docstring)
            rec = register_edition(source_id, model, ed["period"], registry)
            registry_ids.add(source_id)
            store.event(source=source_id, target="registry", url=stable,
                        kind="provider-live", outcome="registered-from-hub",
                        edition=ed["period"], first_seen=rec.get("first_seen"),
                        via="meta-hub")
            print(f"  REGISTERED {source_id}: the hub lists the edition "
                  f"'{ed['period']}'")
        tslug = cap.target_slug("provider-live", stable)
        try:
            raw, meta = cap.fetch(ed["url"])
        except Exception as exc:  # noqa: BLE001
            errors += 1
            store.event(source=source_id, target=tslug, url=stable, kind="provider-live",
                        outcome="error", error=repr(exc), via="meta-hub")
            print(f"  ERROR {ed['period']}: {exc!r}")
            continue
        sha = cap.sha256_hex(raw)
        if sha == store.last_sha(source_id, tslug):
            store.event(source=source_id, target=tslug, url=stable, kind="provider-live",
                        outcome="unchanged", sha256=sha, via="meta-hub")
            print(f"  unchanged {ed['period']} ({sha[:12]})")
            continue
        ext = cap.guess_ext(meta["content_type"], path, raw)
        text, notes = cap.extract_text(raw, ext)
        text_sha = (cap.zip_content_key(notes) if ext == ".zip"
                    else cap.canonical_text_sha(text) if text else None)
        # a re-issued file whose canonical text is unchanged (re-render, metadata
        # churn) is not a new version — same rule as run_capture applies to HTML.
        # The stored text is what the extractor of ITS day read: after an
        # extractor bump the same document reads differently (pypdf 6.21.4 spaces
        # some words apart), so the last version is re-read with today's before a
        # re-upload counts as new - on 28 Nov 2026 Meta's re-upload of Muse Ember
        # minted a version whose text was identical.
        last_text = store.last_text_sha(source_id, tslug)
        matched_via = None
        if text_sha and text_sha != last_text and last_text_now(store, source_id, tslug) == text_sha:
            matched_via = "the last version, re-extracted with the current extractor"
        if text_sha and (text_sha == last_text or matched_via):
            store.event(source=source_id, target=tslug, url=stable,
                        kind="provider-live", outcome="unchanged-content",
                        sha256=sha, text_sha256=text_sha, via="meta-hub",
                        **({"matched_via": matched_via} if matched_via else {}))
            print(f"  unchanged-content {ed['period']}")
            continue
        rel, manifest = cap.store_new_version(
            store, source_id=source_id, provider="Meta", model=model,
            kind="provider-live", tslug=tslug, event_url=stable,
            raw=raw, meta=meta, ext=ext, text=text, notes=notes,
            text_sha=text_sha, wayback_url=ed["url"],
            extra_notes=[
                "fetched via signed CDN URL embedded in transparency hub JSON; "
                "stable key = hub edition label (CDN path rotates per re-issue)",
                {"stable_base": path, "hub_period": ed["period"],
                 "edition_key": stable}],
            managed="meta_hub", event_extra={"via": "meta-hub"})
        changed += 1
        print(f"  NEW {ed['period']} sha={sha[:12]} {len(raw):,}B ots={manifest['ots'].get('ok')}")
    print(f"done: {changed} new versions, {errors} fetch errors")
    # non-zero on fetch errors so the workflow's health gate can fire (data
    # already stored/committed for the editions that succeeded)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
