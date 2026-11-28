"""Prune a capture from the corpus, with full provenance. The ONLY sanctioned way
to remove a capture: it proves the capture is genuinely redundant before touching
anything, then removes the directory, repairs state.json, and appends a fully
attributed prune event (ts, sha256, reason) that verify_corpus C4 requires for all
prunes after the 20 Aug 2026 log-correction event.

A capture qualifies in exactly three cases, and in no other:

1. NOISE (`pruned-noise`) — its canonical text is identical to the PREVIOUS
   version of the same target: the bytes changed, the content did not (banner
   churn, re-serialization). Judged first on the stored extracts and, when those
   differ, on both captures re-extracted from their stored bytes by the current
   extractor - the comparison the change ledger makes - so a stored extract that
   carried the page around a document (Hugging Face's sidebar counters around
   SmolLM3's summary, Bria's site menu around its in-page summary) does not make
   identical content look different. The event records which basis decided.
2. DUPLICATE (`pruned-duplicate`) — another capture the ledger still stands behind
   holds the same bytes, sha256 for sha256. Upstream renames mint these: AIAL
   renamed 100 evaluation files on 14 Sep 2026, and the harvest stored 57 states it
   already held while 136 regenerated pages were filed under the tracker instead of
   under their model. The event names the capture the content survives in, so
   nothing the ledger held becomes unfindable.
3. SUBSTITUTE (`pruned-substitute`) — not the document at all: an HTML page served
   at a document's address in place of it (an outage or login page), on a target
   that is not a rendered page, with the version before it AND a later version
   stored as the document itself. On 16 Sep 2026 the Commission's template
   addresses served sorry.ec.europa.eu for an hour, and both outage pages were
   stored as versions of the official template. The event keeps the page's hash,
   the address it was served at, its final address, and the two document
   versions it sat between.

For noise and duplicates the removed capture's content survives in a retained
capture; a substitute was never the document's content. Every event records the
removed sha256, so it stays identifiable forever.

Usage:
  python crawler/prune_capture.py <source_id> <target_slug> <capture_ts> --reason "..."
  python crawler/prune_capture.py --batch <file.tsv> --reason "..."

A batch file is one capture per line — source_id, target_slug, capture_ts,
separated by tabs. A capture listed in the batch never counts as the survivor of
another, so a batch can never remove both copies of the same bytes.
"""
import argparse
import datetime
import json
import shutil
import sys
from pathlib import Path

import capture as cap

DATA = Path(__file__).resolve().parent.parent / "data"
NOISE, DUPLICATE, SUBSTITUTE = "pruned-noise", "pruned-duplicate", "pruned-substitute"
# formats a document target is stored in (run_capture.DOCUMENT_FORMATS)
DOCUMENT_STORED = (".pdf", ".docx", ".doc", ".zip", ".md", ".txt", ".yaml", ".yml",
                   ".json")


def _manifest(root: Path, rel_dir: str) -> dict:
    try:
        return json.loads((root / rel_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def canonical_now(root: Path, rel_dir: str, manifest: dict):
    """Canonical text hash of a capture re-extracted from its stored bytes by the
    current extractor, read as the change ledger reads it (a summary published as
    a web page without the site's header, navigation and footer). None when the
    bytes or a text are not there."""
    stored = str(manifest.get("stored_as") or "")
    p = root / rel_dir / stored
    if "." not in stored or not p.exists():
        return None
    ext = "." + stored.split(".", 1)[1]
    from build_registry import INPAGE_DOC_URLS
    inpage = ext == ".html" and (manifest.get("http") or {}).get("url") in INPAGE_DOC_URLS
    text, _notes = cap.extract_text(p.read_bytes(), ext,
                                    **({"inpage": True} if inpage else {}))
    return cap.canonical_text_sha(text) if text else None


def noise_basis(root: Path, earlier_dir: str, victim_dir: str, victim: dict):
    """How the victim is known to repeat the previous version's content, or None."""
    victim_text = victim.get("text_sha256")
    if not victim_text:
        return None
    earlier = _manifest(root, earlier_dir)
    if earlier.get("text_sha256") == victim_text:
        return "stored extracts"
    a = canonical_now(root, earlier_dir, earlier)
    if a and a == canonical_now(root, victim_dir, victim):
        return "re-extracted from the stored bytes with the current extractor"
    return None


def _stored_ext(root: Path, rel_dir: str) -> str:
    stored = str(_manifest(root, rel_dir).get("stored_as") or "")
    return "." + stored.split(".", 1)[1] if "." in stored else ""


def substitute_between(root: Path, versions: list, idx: int, manifest: dict):
    """(previous document dir, next document dir) when versions[idx] is a page
    served at a document's address in place of the document, else None: stored
    as HTML, not a rendered capture (a rendered target's versions are all pages),
    with the version before it and a later one stored as the document. The later
    one is what proves the page a stand-in rather than the document's successor."""
    if idx == 0 or not str(manifest.get("stored_as") or "").endswith(".html"):
        return None
    if (manifest.get("http") or {}).get("rendered"):
        return None
    before = versions[idx - 1]["dir"]
    if _stored_ext(root, before) not in DOCUMENT_STORED:
        return None
    after = next((v["dir"] for v in versions[idx + 1:]
                  if _stored_ext(root, v["dir"]) in DOCUMENT_STORED), None)
    return (before, after) if after else None


def survivors(state: dict, victims: set) -> dict:
    """sha256 -> [(state key, capture dir)] for every capture that is still in the
    corpus, and stays in it, after this run.

    A capture queued for removal is not one, so a batch cannot take both copies of
    the same bytes; neither is a capture under a retired entry, because a survivor
    has to be a capture the ledger still stands behind.
    """
    out = {}
    for key, entry in state.items():
        if entry.get("retired"):
            continue
        for v in entry.get("versions", []):
            if (key, v["dir"]) in victims:
                continue
            out.setdefault(v["sha256"], []).append((key, v["dir"]))
    return out


def prune_one(root: Path, state: dict, source_id: str, target_slug: str,
              capture_ts: str, reason: str, twins: dict):
    """Remove one capture and repair its state entry.

    Returns (event, None) when it was removed, (None, refusal) when it was not.
    Nothing is touched on a refusal.
    """
    key = f"{source_id}::{target_slug}"
    entry = state.get(key)
    if entry is None:
        return None, f"no state entry {key}"
    versions = entry.get("versions", [])
    idx = next((i for i, v in enumerate(versions)
                if v["dir"].rstrip("/").endswith("/" + capture_ts)), None)
    if idx is None:
        return None, f"no version of {key} captured at {capture_ts}"
    victim = versions[idx]
    manifest = _manifest(root, victim["dir"])
    if not manifest:
        return None, f"{victim['dir']} has no readable manifest"
    victim_text = manifest.get("text_sha256")

    # noise: the canonical text of the PREVIOUS version. Only the previous one
    # counts — a capture whose sole identical neighbour comes later is the earliest
    # dated sighting of that content (its OTS proof and fetch time are evidence of
    # when it was first observed), never noise.
    earlier = versions[idx - 1] if idx > 0 else None
    basis = (noise_basis(root, earlier["dir"], victim["dir"], manifest)
             if earlier is not None else None)
    noise = basis is not None
    # substitute: checked before duplicate, so a stand-in page is never recorded
    # as surviving in another copy of the same stand-in
    between = None if noise else substitute_between(root, versions, idx, manifest)

    # duplicate: the same bytes, retained elsewhere. A twin under the same source
    # is preferred, so the survivor named is the one a reader of this model's page
    # can see.
    same_bytes = [t for t in twins.get(manifest.get("sha256"), [])
                  if t[1] != victim["dir"]]
    here = [t for t in same_bytes if t[0].split("::")[0] == source_id]
    twin = (here or same_bytes or [None])[0]

    if not noise and between is None and twin is None:
        return None, ("canonical text does not match the previous version, it is "
                      "not a page served between two captures of the document, and "
                      "no retained capture holds these bytes — a content-bearing "
                      "capture, or the earliest sighting of its content")

    shutil.rmtree(root / victim["dir"])
    del versions[idx]
    if versions:
        entry["last_sha256"] = versions[-1]["sha256"]
        entry["last_capture"] = versions[-1]["dir"]
        entry["last_text_sha256"] = _manifest(root, versions[-1]["dir"]).get("text_sha256")
    else:
        # the chain is empty; tail pointers into a directory that no longer exists
        # would dangle, and every reader of state would follow them
        for tail in ("last_sha256", "last_capture", "last_text_sha256"):
            entry.pop(tail, None)

    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    event = {"ts": ts, "source": source_id, "target": target_slug,
             "outcome": NOISE if noise else (SUBSTITUTE if between else DUPLICATE),
             "dir": victim["dir"],
             "sha256": manifest["sha256"], "text_sha256": victim_text,
             "reason": reason, "via": "prune_capture"}
    if noise:
        # the content survives in the version before it, on this basis
        event["noise_basis"] = basis
        event["same_content_as"] = earlier["dir"]
    elif between:
        http = manifest.get("http") or {}
        event["served_at"] = http.get("url")
        event["final_url"] = http.get("final_url")
        event["content_type"] = http.get("content_type")
        event["between"] = list(between)
    else:
        twin_source, twin_target = twin[0].split("::", 1)
        event["survives_in"] = {"source": twin_source, "target": twin_target,
                                "dir": twin[1]}
    return event, None


def _write(state_p: Path, state: dict, events_p: Path, event: dict) -> None:
    cap.atomic_write_text(state_p, json.dumps(state, indent=2))
    with open(events_p, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(event) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_id", nargs="?")
    ap.add_argument("target_slug", nargs="?")
    ap.add_argument("capture_ts", nargs="?")
    ap.add_argument("--batch", help="TSV of source_id, target_slug, capture_ts")
    ap.add_argument("--reason", required=True)
    args = ap.parse_args()

    if args.batch:
        if args.source_id:
            print("REFUSED: give a batch file or one capture, not both")
            return 1
        wanted = []
        for line in Path(args.batch).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) != 3:
                print(f"REFUSED: {args.batch} line is not three tab-separated "
                      f"fields: {line!r}")
                return 1
            wanted.append(tuple(p.strip() for p in parts))
    elif args.source_id and args.target_slug and args.capture_ts:
        wanted = [(args.source_id, args.target_slug, args.capture_ts)]
    else:
        print("REFUSED: give source_id, target_slug and capture_ts, or --batch")
        return 1

    state_p, events_p = DATA / "state.json", DATA / "events.jsonl"
    state = json.loads(state_p.read_text(encoding="utf-8"))

    victims = set()
    for source_id, target_slug, capture_ts in wanted:
        entry = state.get(f"{source_id}::{target_slug}", {})
        for v in entry.get("versions", []):
            if v["dir"].rstrip("/").endswith("/" + capture_ts):
                victims.add((f"{source_id}::{target_slug}", v["dir"]))
    twins = survivors(state, victims)

    pruned = 0
    for source_id, target_slug, capture_ts in wanted:
        event, refusal = prune_one(DATA, state, source_id, target_slug, capture_ts,
                                   args.reason, twins)
        if refusal:
            print(f"REFUSED {source_id}::{target_slug} {capture_ts}: {refusal}")
            if not args.batch:
                return 1
            continue
        _write(state_p, state, events_p, event)
        pruned += 1
        where = event.get("survives_in", {}).get("dir")
        print(f"pruned {event['dir']} (sha {event['sha256'][:12]}) — "
              + (f"content survives in {where}" if where
                 else "hash preserved in the event log"))
    if args.batch:
        print(f"pruned {pruned} of {len(wanted)} capture(s)")
    return 0 if pruned == len(wanted) else 1


if __name__ == "__main__":
    sys.exit(main())
