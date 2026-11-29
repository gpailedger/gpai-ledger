# Operational runbooks

Procedures for the corpus operations that are not part of the automated sweep.
Everything here preserves the ledger's core invariant: **nothing is ever silently
removed or altered** — every operation leaves an event in `data/events.jsonl` and
the prune rule (content-identity with a retained capture) means no content
is ever lost.

## Pruning a capture (noise, a duplicate of one kept elsewhere, or a stand-in page)

A capture qualifies in three cases and no other. **Substitute**: an HTML page
served at a document's address in place of the document — an outage or login
page — on a target that is not rendered, with the version before it and a later
version stored as the document itself (the later one is what proves it a
stand-in, not the document's successor). The event keeps its hash, `served_at`,
`final_url`, `content_type` and the two document versions it sat `between`. On
28 Nov 2026 this removed the Commission template's two 16 Sep outage pages
(sorry.ec.europa.eu); since then the sweep records such a page as an error and
never stores it. **Noise**: its canonical text is
identical to the version before it on the same target (byte churn without content
change: banners, re-serialization) — by the stored extracts, or, when those
differ, with both captures re-extracted from their stored bytes by the current
extractor, which is how the change ledger compares them; the event's
`noise_basis` says which, and `same_content_as` names the version the content
survives in. The re-extraction basis exists because a stored extract can carry
the page around a document: on 28 Nov 2026 it let 61 SmolLM3 captures (Hugging
Face's sidebar counters, the Space's app identical in every one) and 7 Bria
captures (its site menu) go as noise. **Duplicate**: another capture the ledger still
stands behind holds the same bytes, sha256 for sha256 — what an upstream rename
produces when the same file arrives under a new name. Never prune a
content-bearing version.

```
python crawler/prune_capture.py <source_id> <target_slug> <capture_ts> --reason "..."
python crawler/prune_capture.py --batch <file.tsv> --reason "..."
```

The batch file is one capture per line: source id, target slug, capture timestamp,
tab-separated. A capture listed in the batch never counts as the survivor of
another, so a batch cannot remove both copies of the same bytes, and neither does
a capture under a retired entry.

The tool refuses anything that fails both tests, repairs `state.json` (dropping the
tail pointers when a chain empties), and appends a `pruned-noise` or
`pruned-duplicate` event carrying the pruned file's sha256, a precise timestamp,
the reason, and — for a duplicate — the capture its content survives in.
`verify_corpus.py` (C4) fails the build if a prune appears without those fields. Do
not delete capture directories by hand.

## Provider objection / dispute

When a provider objects to full-text archiving (contact address is on the About
page), or any party disputes a capture:

1. Acknowledge within a few days; record the correspondence date.
2. For an archiving objection: add the source id with a short public reason to
   `RESTRICTED_SOURCES` in `crawler/build_registry.py`, then rebuild the registry
   (the flag lives in code so registry rebuilds preserve it; it lands in
   `sources.json` as a `restricted` field). From the next site build, version pages for
   that source publish structured facts only — hashes, sizes, text length, inner
   files, OTS proof, Wayback link — and the document bytes and extracted text are
   no longer served. Captures continue (the hash chain must not break).
3. For a factual dispute (e.g. "this was never published"): the manifest, OTS
   proof, and Wayback snapshot are the record; reply with the verification steps
   from the Methodology page. If our record is actually wrong, publish a dated
   correction note on the affected report/page — never edit history.
4. Log the outcome as an event (`outcome: "dispute"`, with a note) so the
   append-only log carries the dispute's existence.

## Drift events (a provider changed a summary)

`analyze_drift.py` runs in the daily sweep and maintains two things:

- **`reports/version-diffs.json`** — a durable ledger with one record per
  consecutive version pair of every target (`source::target::from_dir>to_dir`):
  `identical-text` (bytes changed, the extracted text did not — re-serialisation),
  `changed` (with `word_delta`, `similarity` and the word-level opcodes in
  `changes`), `method-changed` (the text differs but the two captures were made
  with different capture methods — rendering, frames or consent handling — so
  the difference is not evidence of a content change) or `no-text`. Stored
  extracts are compared first; when they differ,
  BOTH captures are re-extracted from their stored bytes with the current
  extractor before the verdict is given, so a change of extractor version can
  never read as a provider edit (`compared_via` names the tool used on each
  side — pypdf for PDF/ZIP, beautifulsoup4 for HTML, a plain decode for
  markdown/text — and `same_tool` says whether it was one tool on both sides).
  When a side cannot be re-extracted (bytes missing, extractor failure or
  deadline) the stored extracts decide and the verdict is `changed-unverified`:
  a candidate that the site reports as "not verified as a content change" and
  never publishes as one. Identity is case-sensitive on Unicode word
  characters, keeps tick/cross glyphs (the template's boxes) and digit
  separators (1.5 and 1,5 are not 15), and ignores spacing, hyphenation and
  other punctuation; a block of whole words that only moved — four or more
  words anywhere, or a shorter block of two or more that is the entire deleted
  or inserted run (a running header on another page) — is counted under
  `moved_words`, not `word_delta`; a transposition inside a word is an edit,
  and a phrase two rewritten paragraphs happen to share counts as changed. Each record names
  the rule version it was computed under; if the rule changes, the record is
  recomputed and the earlier verdict kept under `prior_verdicts`. The site
  takes every "content changed" row note and every `/changes/` (Atom) entry
  for a content change from this ledger, falling back to the stored text
  hashes (or, for documents without text, the byte hashes) only for a pair
  that has no record yet. A bundle's entry names its members instead of a word
  count (the manifests' `inner_file` / `inner_sha256` records: added, removed,
  changed, renamed).
- **The other two kinds of `/changes/` entry** (since 29 Nov 2026) are not
  pairs and are derived by `site/build.py` at build time, nothing stored:
  *New summary* — a published model's earliest capture of any copy of its
  summary (provider copy or AIAL's archived copy), wherever that capture is
  filed (AIAL's tracker often holds the bytes weeks before the model is
  registered), skipped on the archive's first day and when the bytes were
  first carried by a bundle or by another published model, which announced
  them already; *No longer resolves* / *Was unavailable* — an absence episode
  on a provider's own copy confirmed by the witness or the operator (never by
  the runner's own consecutive 404s), voided by any sighting of the document
  alive, ended by the next successful fetch or by a relocation that replaced
  the address. Atom ids: a content change keeps its capture permalink; a first
  capture is `<model page>#first-capture`; an absence is
  `<model page>#absence-<target>-<confirmation time>`.
- **`reports/drift-latest.md` / `.json`** — the live-vs-archive view per
  published source, overwritten each run: `identical-bytes`; `same-content`
  (extracted text identical under the same treatment); `near-identical`
  (similarity ≥ 0.995 but the text differs — `word_delta` and the opcodes are
  listed: a one-word edit in a long document lands here, never under
  `same-content`); `DRIFT-CANDIDATE` (similarity < 0.995); and the structural
  verdicts `capture-method-change`, `bundle-covered`, `inpage-baseline`,
  `format-mismatch`, `incomplete`. Every row that has a document capture also
  carries `self_history`: the newest version's ledger verdict against its own
  previous version.

Procedure:

1. `near-identical`, `DRIFT-CANDIDATE`, `self_history: changed` and
   `changed-unverified` are candidates, never conclusions. Read the opcodes (`changes`) and confirm from
   the two `extracted.txt` files, sha-pinned (never compare by path order).
2. Classify: substantive disclosure change vs layout/date churn. Single-word
   changes can be substantive (the Muse Spark June→July date extension) — the
   ledger surfaces them; do not filter by length.
3. If substantive: write a dated report under `reports/`, quoting old/new with
   both capture ids and hashes.
4. Never overwrite a verdict: corrections to an earlier report are appended as
   dated correction notes.

## Scope repack (excluded members in a bundle)

Provider bundles may contain documents outside Art. 53 scope (including
confidential-marked material). `derived_targets.py` filters these at capture
time via `capture.filter_zip_art53`: excluded members are recorded by name and
SHA-256 in the manifest (`members_not_stored`) but their bytes are never stored
or served. If scope rules change, a repack of an existing capture must append a
`scope-repack` event carrying `prior_sha256` (verify_corpus C4 uses it to
account for the replaced capture directory).

## A host that is down (one origin must not consume the sweep)

Every target on an unreachable host costs the full fetch timeout times its
retries before failing. On 29 Aug 2026 twenty-one connection timeouts to one
host spent the sweep's wall-clock budget and left sixty-eight other targets
unchecked. After `HOST_FAILURES_BEFORE_SKIP` (3) consecutive failures **where
the origin never answered at all** — connection refused, timed out; a 404 is an
answer and never counts — the remaining targets on that host are recorded as
`host-unreachable` events without a network attempt, a `host-unreachable-summary`
event names the host and lists them, and the time goes to hosts that are up. Any
answer from the host clears the count, and the next sweep starts fresh.

Those first failures are logged exactly as they happened, but they **do not
redden the run**: they and the skips that follow are one outage, and the split at
three is arbitrary. A red run keeps meaning "a document this project tracks needs
attention" rather than "someone else's server was down" — which for two days in
August was noise that could have masked something real. The outage is still
plainly visible: the `host-unreachable-summary` event carries `outage_errors`,
and the sweep prints the host and the count. Anything the host *did* answer —
a 404, a 500, a changed document — counts as it always has. If a host you depend
on is down for days, the signal to watch is that summary event, not the exit
code.

## Absence claims (404/410 on a previously captured target)

A 404 from a single vantage point is not evidence of absence — GitHub-hosted
runners (Azure, US) have been observed receiving intermittent 404s for a document
that was live from every other network (MAI Image 2, 22 Aug 2026). For a target
with a prior stored capture, `run_capture.py` therefore:

1. **Re-checks once** after `GPAI_RECHECK_DELAY` seconds (default 45, clamped to
   0–300), using the same capture method (plain fetch or browser render). If the
   re-check fails for a reason that is NOT a 404/410 (timeout, 5xx, 403…), the
   event is a **plain error** — it reddens the run like any network failure and
   carries both observations, but it is never treated as an absence claim.
2. **Asks an independent witness** — `capture.wayback_witness`: a fresh Save Page
   Now capture read back through its replay. The request sends `capture_all=1`
   and no reuse window: SPN2 archives only 200 answers otherwise ("By default,
   only pages with HTTP status 200 OK are captured"), which is why from August to
   November 2026 every witness of a dead document ended in a finished job with no
   capture (87 times in November alone) and read as inconclusive. Only a replay
   carrying a `Memento-Datetime` **not older than the request** counts (Wayback
   redirects to the *nearest* capture and SPN can return a deduplicated one):
   fresh 200 ⇒ `live`, fresh 404/410 ⇒ `absent`. When no capture comes back, the
   job's own verdict decides: `error:not-found` ("Target URL not found
   (status=404)") is the Archive's crawler, from the Archive's network, being told
   404 just now ⇒ `absent`. Anything else ⇒ `inconclusive` (a stale snapshot, an
   un-replayable capture, any other job verdict, an SPN refusal or rate limit —
   the reason, including the verdict, is recorded). The witness is the Internet
   Archive's crawler: a *second datacenter vantage*, not a residential one. The
   witness record carries SPN's own answer (`spn_status`, `spn_verdict`,
   `spn_job`) separately from the replay it may have redirected to. At most
   `MAX_WITNESSES_PER_RUN` witnesses are consulted per run, and an SPN refusal
   with 429 stops further witnesses for the run. A target whose absence is
   already confirmed is re-witnessed one day a week (the same stable per-URL day
   as the forced full fetch), so it does not take a daily slot from an
   unconfirmed claim — before 28 Nov 2026 the same first five targets in registry
   order took every slot, every day. Whenever no witness is consulted,
   `witness_skipped` records why (`no-wayback`, `already-confirmed`, `budget`,
   `rate-limited`).
3. **Classifies and records** the event with `vantage`, both `observations`
   (status, diagnostic headers, error — never backfilled across observations),
   `witness` (or `witness_skipped`), `absent_on` (the distinct UTC dates of the
   current unbroken absence streak, including today; the event's `ts` and these
   dates come from one clock reading), and
   `absence`: **`confirmed`** only when an independent vantage saw the absence
   too — the witness replayed a fresh 404/410 (`confirmed_by: ["witness"]`), or
   the operator fetched a 404/410 from a second network with
   `crawler/attest.py` (`confirmed_by: ["operator"]`);
   **`persistent`** when the absence has been observed from the runner alone on
   `PERSISTENT_AFTER_DAYS` distinct UTC dates with the most recent prior one
   within `ABSENCE_WINDOW_DAYS` (`confirmed_by: []`; same-day re-runs count
   once; any successful fetch resets the streak; plain errors neither reset nor
   count; calendar adjacency is not required so a single missed sweep does not
   break it). A persistent absence reddens the run and feeds the relocation
   hunt exactly like a confirmed one, but it is never called confirmed: one
   datacenter vantage cannot tell a removed document from an address being
   refused — on 23 Aug 2026 two documents that were live from every other
   network were 404 from the runner on two consecutive dates while the Archive
   was unreachable from it (events before that date labelled `confirmed` with
   `confirmed_by: ["consecutive-days"]` are what is now called persistent). A
   day on which a fresh witness saw the document live, or on which the operator
   attested it live, restarts the streak and vetoes this route until that
   sighting is older than `ABSENCE_WINDOW_DAYS` (recorded as
   `last_live_witness`);
   **`contradicted`** when a fresh witness saw the document live — the runner
   cannot see what other networks can (these events carry `contradicted_on` and
   `consecutive_contradicted_days` instead of `absent_on`); **`unconfirmed`**
   otherwise.
   Several registry sources can share one URL: if a later source fetches that
   URL live in the same run, every claim already recorded for it in that run is
   superseded by a `recheck-recovered` event (`recovered_by` names the source
   whose fetch succeeded, `prior_absence` what it supersedes) and the run's
   health gate is corrected — the run itself holds the proof the 404 was
   transient.

**What the site says.** From the first confirmation, the model page carries
"The provider's copy of this document no longer resolves", the date, and how it
was corroborated (an Internet Archive capture, a second network, or both); the
status table marks the row "(provider copy no longer resolves)". The status
badge stays *published* — the summary was published, and every archived version
with its hash and proof remains exactly where it was. The banner disappears by
itself as soon as the document is fetched again, a witness sees it live, or the
operator attests it live.

**Red run with a persistent absence — what to do.** From a network that is
not a datacenter (your own), run `python crawler/attest.py --source <id>`: it
fetches the archived URL through the sweep's guarded fetch and appends one
event — `live-attested` (status, size, SHA-256, whether the bytes equal the
archived version) or, on a 404/410, a second-vantage `confirmed` absence.
Nothing is minted; a changed document is captured by the sweep. Commit
`data/events.jsonl` as the project identity. A runner that stays blind to a
live document needs a route change (rendered fetch, alternative URL,
relocation), not repeated attestations: the single-vantage route reddens
again once the attestation is older than `ABSENCE_WINDOW_DAYS`.

Only **confirmed** and **persistent** absences count toward relocation-hunt
streaks. What reddens the run is narrower, so that red keeps meaning "new or
unresolved":

- the **first** confirmation of an absence in a streak — news, and worth a look;
- every **persistent** one — a single vantage, still unresolved, waiting for the
  operator to attest it from another network;
- a confirmed absence that has already been confirmed on an earlier date of the
  same streak does **not** redden the run again (`known_absence` in the sweep
  summary). By then the model page states that the provider's copy no longer
  resolves, with the date and the corroborating vantages, so repeating it daily
  would only teach the operator to ignore red. Any successful fetch, a live
  witness or an operator attestation clears the streak, and the next
  disappearance is news all over again.

Unconfirmed and contradicted absences are fully logged
and do not redden the run — except that contradictions on
`CONTRADICTED_ALERT_DAYS` distinct dates of the current streak (the most recent
prior one within `ABSENCE_WINDOW_DAYS`; an inconclusive day in between does not
reset the count) redden it with a distinct "vantage problem" failure, without
claiming absence. Neither confirmation route is a residential observation: a
published dark-window report must cite at least two independent observations,
at least one of them non-datacenter (the operator's own check).

Observed live on 22 Aug 2026: a replay of an archived 404 returns HTTP 404 with
`Memento-Datetime`; a never-archived URL replays as 404 *without* it; SPN
answered 523 with no capture for a dead origin (hence the day route).

**A page served in place of a document.** A target whose last version is a
document (PDF, DOCX, zip, text) and that now answers with an HTML page is
recorded as a plain error — with the page's hash, final URL and content type,
`page_for_document: true` — and never stored as a version. On 16 Sep 2026 the
Commission's template addresses redirected to `sorry.ec.europa.eu` for an hour;
both outage pages were stored as versions of the official template and the
change feed announced two template changes that never happened. No document
target in the corpus had ever legitimately turned into a web page (checked
28 Nov 2026). If one ever does, it is red until a person decides what it is.

## OTS / Wayback self-healing

Both run inside the daily sweep and need no operator action:

- `upgrade_ots.py` first stamps any capture whose original submission failed
  (`restamped_at` recorded — a late stamp still proves existence no later than
  its date), then upgrades pending attestations to bitcoin anchors.
- `retry_wayback.py` works the queue of captures with no witness of their own:
  a manifest with no `wayback` block at all (an early capture from before the
  save step existed — 43 of these were invisible to the tool until 28 Aug
  2026), a recorded failure, or a snapshot that is **older than the capture it
  is attached to**. That last case matters: Save Page Now does not always crawl
  anew, and a capture it hands back from months earlier witnesses the page's
  earlier state, not the document we stored (the corpus held one 222 days
  older). `wayback_save` therefore records `fresh` (the snapshot is no more
  than `WAYBACK_FRESH_SLACK_S` — one hour — older than the request) and
  `same_url` (the snapshot archives the address we asked for, not a redirect
  target such as a CDN or signed URL). Only a fresh snapshot counts as a
  witness; the rest stay in the queue. At most `MAX_PER_RUN` (25) are retried
  per sweep, captures with nothing archived first, and the pass also stops at a
  wall-clock budget (`GPAI_WAYBACK_BUDGET`, default 600 s): a refused save
  blocks until its own timeout, and 25 of those cost half an hour of sweep on
  28 Aug 2026. It stops sooner still after
  `TRANSPORT_FAILURES_BEFORE_STOP` (3) dropped connections or timeouts in a
  row — that is the Internet Archive refusing this runner rather than answering
  about the URLs, and hammering it is both futile and impolite. Such transport
  failures never count toward the per-target caps (`MAX_ATTEMPTS` answered
  attempts, `MAX_ATTEMPT_DAYS` distinct dates, signed URLs never), which then
  mark `gave_up`.

  **Save Page Now needs an account.** Its API answers an unauthenticated caller
  with "You need to be logged in to use Save Page Now", and the anonymous
  `/save/<url>` path is rate-limited per IP — a GitHub runner's datacenter
  address is throttled into dropped connections, which is why CI archived
  nothing on 23, 26 and 28 Aug while the same URLs saved fine from a
  residential network. With `GPAI_IA_ACCESS_KEY` / `GPAI_IA_SECRET_KEY` in the
  environment, `wayback_save` uses the authenticated SPN2 API instead: it POSTs
  a capture job and polls `/save/status/<job_id>` until the Archive names the
  capture, so the recorded snapshot is the one it actually made. Without the
  keys nothing changes and the anonymous path is used.

  To set them up: sign in at archive.org, take the pair from
  <https://archive.org/account/s3.php>, and add them as repository secrets
  named `IA_ACCESS_KEY` and `IA_SECRET_KEY` (Settings → Secrets and variables →
  Actions). The daily sweep passes them to the capture and retry steps only.
  They are never printed; treat them as credentials — rotate on that page if
  they ever leak. Prefer an account registered to the project address rather
  than a personal one, for the same reason every other public surface uses it.

  **Credentials are not a cure for the runner's network.** With the secrets in
  place the sweep does take the authenticated path — a failed refresh records
  `last_refresh_via: spn2` — but on 28 Aug the runner still could not open a
  TCP connection to web.archive.org at all (`NewConnectionError` on
  `POST /save`), so the request never reached the point where a credential
  matters. Connectivity from GitHub's runners is intermittent rather than
  absent: some saves succeeded earlier the same morning. The retry pass is
  built for exactly this — transport failures cost a target nothing, the pass
  stops after three in a row, and the snapshot already held is never traded
  away — so CI will pick captures up opportunistically whenever the Archive is
  reachable.

  The reliable route stays a local run:
  `GPAI_WAYBACK_BUDGET=540 python crawler/retry_wayback.py` from a
  non-datacenter network, then commit `data/`. Exporting
  `GPAI_IA_ACCESS_KEY` / `GPAI_IA_SECRET_KEY` for that run also exercises the
  credentials themselves, which CI has not yet been able to do.
  OpenTimestamps is the primary provenance and is complete; Wayback is a
  best-effort second witness. A retry never costs us evidence: if the new save fails, the
  older snapshot stays as the record and only `last_refresh_attempt` is added.
  `retry_wayback.py --verify` re-checks recorded snapshots and demotes dead
  ones so they re-enter the queue. Run `--verify` manually about once a
  month — Save Page Now acceptance does not guarantee durable indexing.
  The version page names what it has: a snapshot older than the capture is
  captioned as pre-existing, and one that followed a redirect says so.

## The decision queue (answering by e-mail)

Some candidates cannot be judged by a machine: a document that may or may not be
an Article 53(1)(d) summary, or a company nobody has assessed, whose source id
would become a permanent public URL this project promises never to rename. Those
go to `reports/unattributed-leads.json` instead of into the ledger.

Since 31 Aug 2026 nothing consumes that file. The approval queue is retired: AIAL's
evaluation metadata names the document URL for every model they list, so the
judgement it collected is answered upstream, and a model they do not list carries
no grade for FilingBench to reason from. The leads are still written, because AIAL
is one small academic project with one repository — if it stopped, that file is
where an independent list would start. **It is a record, not a queue: nothing in it
is waiting for anyone.**

The loop needs no new credentials and nothing new to remember:

1. `probe_missing.py` (and, in future, the weekly hunt's own candidates) call
   `decisions.add_candidates()`; the queue is committed with the hunt results.
2. The hunt then runs `python crawler/decisions.py propose`, which opens one
   GitHub issue per queued candidate, labelled `decision`. GitHub e-mails the
   repository owner.
3. **Reply to that e-mail.** GitHub turns the reply into an issue comment. The
   line that counts is one of:
   `/approve` · `/approve id=org/model` · `/reject <reason>`
   The first command line wins, so a quoted thread cannot re-trigger an older
   instruction.
4. `.github/workflows/decisions.yml` fires on the comment, records the answer in
   `crawler/decisions.json`, commits it, then answers and closes the issue.
5. `build_registry.py` merges approvals on the next refresh: an approval adds a
   target to an existing source, or creates the source if the id is new, and a
   `provider-live`/`provider-page` target flips `missing` to `published`. A
   rejection is kept so the candidate is never proposed again.

**An approval is not evidence.** It says only "this is worth tracking". The
sweep still fetches the document itself and stores it with a hash, an
OpenTimestamps proof and a Wayback witness before the site asserts anything.

**Only the repository owner is obeyed.** The workflow will not start unless
`author_association == 'OWNER'` and the issue carries the `decision` label, and
`decisions.py` checks the association again itself. Anyone may comment on a
public repository; only the owner's words act. A malformed source id is refused
without recording anything.

To undo an approval: remove its entry from `crawler/decisions.json` and rebuild
the registry (and remove the target from `sources.json` if it has already been
merged). Nothing here ever deletes a capture.

## Tier-1 probe (a missing model's summary appears at the provider's own pattern)

`crawler/probe_missing.py` runs weekly in `hunt.yml`. Providers are consistent
with themselves: if OpenAI serves one model's summary at
`cdn.openai.com/pdf/<slug>-eu-ai-act-public-summary-of-training-content.pdf`,
the same shape is worth trying for the next one. The script learns each
provider's patterns from the targets already in `sources.json` (published,
non-retired, the provider's own host — never AIAL's or the Wayback Machine's
copy), substitutes a missing model's slug, and fetches the result through
`capture.fetch`. A hit is a document in hand, never an inference.

A hit is promoted into `crawler/discovered.json` — merged by
`build_registry.py` exactly like `site_hunt.py`'s `relocations.json`, which adds
the target and flips the source to `published` — ONLY if it clears every one of:

1. HTTP 200 from the provider's own host, through the public-address guard.
2. A format we can read, with text we could actually extract.
3. At least `MIN_MARKERS` Article 53(1)(d) template phrases — a summary, not a
   system card or a policy page.
4. **The text names the model.** Sibling summaries run 95–99 % identical, so
   "it looks like a summary" cannot attribute it. When the name ends in a
   number, a following number rejects the match: a document headed
   "MAI-Image-2.5" is never accepted for "MAI-Image-2". That rule can also
   reject a genuine match followed by an unrelated figure — a false negative
   costs one line in the report, a false positive would put a false publication
   claim on a public ledger.
5. Its canonical text is not already held for a **different** model. Serving one
   model's summary at another's URL is real provider behaviour.

Anything that fetches but fails 3–5 is listed in
`reports/probe-missing-latest.md` for a human and is **not** promoted. Nothing
is ever removed or rewritten; promotion only ever ADDS a target, and the next
sweep captures it with a hash, a timestamp proof and a Wayback witness before
the site asserts anything. Bounds: `--max-per-model` (6), `GPAI_PROBE_BUDGET`
(900 s), a 2 s throttle. A URL already in the registry is never re-probed.

To undo a promotion: delete the entry from `crawler/discovered.json` and rebuild
the registry. To probe one source: `--only <source id>`.

## Registry refresh red (something upstream was held back)

`build_registry.py` rebuilds `crawler/sources.json` from AIAL's eval metadata
every sweep. When the result would mislead, it decides **for the one model
concerned** and writes the rest of the registry:

- a tracked source is never dropped — its committed entry is carried forward
  (`carried_forward`); what its gone AIAL file contributed (the evaluation and
  its page, which 404 by construction) is no longer fetched, the model's AIAL
  metadata is marked `left_registry`, and a source left with nothing to fetch is
  retired with the reason, which its page states;
- a document is never filed under two models — the source that held it in the
  committed registry keeps it; a tracked source left with no document of its own
  keeps its committed entry; a new model whose only document is disputed is held
  out until the dispute is gone;
- two files that build one id: the file that built it before keeps it; when
  neither did, both are held out.

Everything held back is listed in `reports/registry-anomalies.json` (committed
with the corpus) and in the job summary, each with the date it was first seen.
The step exits 2 — red — **only on the day something is first held back**; the
next refresh holding back the same thing is green. An anomaly lapses by itself
when upstream fixes the cause. Until 28 Nov 2026 each of these cases refused the
whole write instead: on 29 Sep one deleted upstream file froze the registry for
every model, and the site with it, for weeks.

A red refresh is still worth reading, because what it held back may need a
decision:

**A tracked source is carried forward** (an upstream rename or removal):

1. Find the cause in the AIAL repo (`evals/*.yaml`): renamed file, changed
   `organization` string, or removed model.
2. A rename or re-labelling keeps the existing id — and its permalinks. AIAL's
   newer files carry the organisation in the filename (`openai-gpt-5.2.yaml`
   replaced `gpt-5-2.yaml`); `eval_slug()` drops that prefix, so most renames
   map back without help. When the filename gives a slug nothing tracks, the
   file is matched on what it SAYS — organisation and model name — against the
   sources already tracked, and an unambiguous match keeps that id, with a NOTE
   naming both. That covers a whole rename wave (100 files on 14 Sep 2026)
   without a human touching anything. It does not fire when the model name
   changed too, which is the case where nothing proves the two files are one
   model: pin the file stem to its old slug in `EVAL_FILE_SLUGS`. A second
   spelling of an organisation goes in `ORG_ALIASES`, a display name in
   `MODEL_NAME_OVERRIDES`.
3. A genuine removal of a model with nothing else to track is retired
   automatically. To date the retirement precisely (the refresh only knows the
   day it noticed), add the id to `RETIRED_SOURCE_IDS` (id → dated reason). Either
   way the source's last committed entry is carried forward flagged `retired`,
   the sweep stops fetching it, and the site keeps its pages and permalinks with
   a "no longer tracked" note and drops it from the tracked count — never
   unpublished.
4. Retire the state entries the old addresses leave behind — `verify_corpus.py`
   lists them under C8 — with a reason that says where the file went.
5. A stale "per AIAL's assessment" attribution never stands: a retired missing
   model's page says it has left AIAL's registry, and a carried-forward
   published model's page says AIAL no longer lists it instead of linking their
   evaluation.

**Two eval files build the same id.** If both evaluate the same model, declare
the second in `DUPLICATE_EVAL_FILES` (file → the id it duplicates, and why). It
is skipped only while another file still builds that id; if that file goes, the
model's committed entry stands and the refresh reports it, so which file
carries the model is decided, not inherited. If they are different models, pin
one of them in `EVAL_FILE_SLUGS`.

**The file a duplicate was declared against is gone** (AIAL deleted
`grok-voice-think-fast-2.yaml` on 14 Sep 2026 and kept the twin, whose header
reads another model's name). Read the surviving file: when its `model_link`,
`org_link`, `public_summary_link` and `archive_file_name` all belong to one
model and only the header disagrees, the header is the error — record it in
`MISLABELLED_EVAL_HEADERS` (file → the header as read, the organisation and
model it is really about, and why) and drop the `DUPLICATE_EVAL_FILES` entry.
The rewrite lapses on its own once AIAL corrects the header, with a note saying
so. Every hand-pin is checked against the files upstream on each refresh, and
one that no file answers to is reported as dead config: that is what this
outage was — a duplicate entry naming a file AIAL had deleted, refusing to
build for three days.

**One document is claimed by more than one model** (a `provider-live` or
`aial-archive` address; rendered hub pages such as a trust centre are exempt).
Read the document before anything else. If it names only one of the models, the
other claim is presenting that model's filing as its own:

- an AIAL entry that links another model's document goes in
  `MISATTRIBUTED_EVAL_FILES` (file → the link as read, and why). It is held out
  while that link stands and taken in again when AIAL changes it, and the
  history harvest will not place its evaluation by that link either;
- a relocation that took another model's document is undone by deleting its
  entry from `crawler/relocations.json` (the file stays, as `{}` if empty: the
  sweep's commit step names it). Retire the captures it produced with the
  reason, and relabel their manifests with the model each is about.

**The harvest and upstream renames.** AIAL's tooling writes renamed files as new
ones, so git reports additions and deletions rather than renames. The history
harvest keys a chain on the file's path, so a rename would open a second chain
holding a state the ledger already has (57 of those on 15 Sep 2026, now
retired). A new path arriving with the git blob a chain already ends on is that
chain's file under a new name — proof, not inference — so the harvest continues
that chain and binds the new path to it in `upstream_aliases`. A rename that
also rewrites the content opens its own chain, as before, and the fallback
`aial/tracker` is excluded: two of its files sharing a blob says nothing about
either.

An eval file that is not readable YAML is skipped with a warning rather than
holding back every other model; if it carried a tracked model, that model is
carried forward like any other.

**A summary a provider's own hub attributes.** Meta's transparency hub lists each
Article 53 summary as an edition of its "EU AI Act Transparency Reports" series,
labelled with the model ("2026 - Muse Wonder"). That label is Meta attributing
its own document, so `meta_hub.py` registers an edition the registry lacks — it
is recorded in `crawler/hub_editions.json`, which every refresh merges, and the
source is added to `sources.json` the same day — instead of capturing it under
an id nothing renders. AIAL listing the model under the same id later takes
over the entry; the captures are unchanged. Until 13 Oct 2026 such an edition
rendered nowhere, the site lint refused to deploy, and the site stayed frozen
for seven weeks. The lint's L11 ("state entry has no registry source") is now a
warning that reddens the run without holding back the deploy.

**Moved documents.** A relocation the hunt confirms (byte identity, or the
similarity rules in "Relocation hunt bounds") names the address it `replaces`;
the refresh stops tracking that address, because it is the same document,
demonstrably elsewhere — before 28 Nov 2026 AIAL's still-unchanged link was
fetched and recorded absent every day. For a dead address in a provider's own
object-store bucket the hunt also reads that bucket's listing under the same
prefix and accepts only a byte-identical object (Google renamed Gemini 3 Pro's
summary inside its bucket on 13 Oct 2026). A GitHub `/blob/` link is normalized
to the raw file, as a Hugging Face one is: a viewer page would mint a version
whenever its host's page furniture changed.

Two upstream faults are handled without a red run, because a new target that
cannot be fetched would otherwise fail every sweep from its first day. An
archived copy the metadata names but AIAL's archive does not hold (checked
against their git tree) is corrected when exactly one archived file differs only
by case, and otherwise left out — unless it is already tracked, in which case its
disappearance is the sweep's to record. A provider address whose host never
serves this crawler the document (a JavaScript file browser, a bot challenge)
goes in `DROP_URL_PREFIXES` with the reason, and AIAL's archived copy carries the
model.

## Dependency refresh

Direct dependencies are pinned in `crawler/requirements.txt`; every transitive
package is pinned in `crawler/constraints.txt`; the test and lint tools (pytest,
ruff) are pinned in the workflow install lines. All three workflows install with
`-r crawler/requirements.txt -c crawler/constraints.txt`, so a run never
resolves anything to "latest". Refresh deliberately — quarterly, or when an
advisory names a pinned package:

1. In a fresh scratch venv (never the operator's base environment):
   `pip install -r crawler/requirements.txt` with the intended bumps, then
   `pip check`.
2. Run the full test suite there, then re-extract every archived PDF with the
   new extractor and compare canonical text against the stored extracts (the
   22 Aug 2026 pypdf 5→6 trial: 35/85 differed slightly, none under the old 0.995
   drift threshold — since 23 Aug the ledger's identity rule is the comparison to
   run; the AES-encrypted Adobe PDFs need `cryptography`). The 28 Nov 2026 trial
   (pypdf 6.16.1 → 6.21.4, 37 advisories; urllib3 2.7.0 → 2.8.0, 3): 58 of the 97
   distinct PDFs extract differently, almost all by spaces inserted inside words
   (960 splits such as "websit es", 29 joins), no word lost, no tick-box glyph
   gained or lost. The identity rule ignores spacing, and the ledger always
   re-extracts both sides of a pair with one tool, so no verdict depends on it;
   only the displayed text of new captures reads slightly worse. pypdf 7.x was
   tried as well and is no better (1,094 splits, 683 joins).
3. Write the resolved set into `constraints.txt` (`pip freeze` minus the direct
   dependencies), commit both files, and watch the next sweep.
4. Do not bump Playwright, beautifulsoup4 or pyyaml casually: a rendering or
   HTML-extraction change mints noise versions across every rendered target.
5. No Dependabot: its merged PRs would add `dependabot[bot]` to the public
   contributor list, which must stay exactly `gpailedger` + `github-actions[bot]`.

## Restore unpushed evidence (the parachute artifact)

When the sweep's commit step cannot push (a rebase conflict on `state.json`
because something else was pushed during the run, a rejected push, a cancelled
or timed-out job), the workflow uploads the day's unpushed commit as a git
bundle artifact named `unpushed-evidence` (retention 30 days) and the run goes
red. The captures, proofs and events of that day exist only there until
restored:

```bash
gh run download <run-id> -n unpushed-evidence          # writes unpushed-evidence.bundle
git bundle verify unpushed-evidence.bundle
git fetch unpushed-evidence.bundle HEAD:refs/heads/parachute
git rebase main parachute      # data/events.jsonl union-merges; resolve state.json by hand
git checkout main && git merge --ff-only parachute && git push origin main
```

The bundle's commit already carries the sweep identity; do not re-author it.
Run `python crawler/verify_corpus.py` before pushing.

## Sweep budget and parse deadline

`run_capture.py` reads `GPAI_SWEEP_BUDGET` (seconds of wall clock for one sweep;
default 6000, clamped to 60–14400; checked between targets). Past the budget the
remaining targets are skipped, a run-level `sweep-budget-exhausted` event lists
the skipped keys, and the run goes red — everything captured before the budget
is still committed. `capture.py` reads `GPAI_EXTRACT_TIMEOUT` (seconds a PDF may
take to parse in its worker process; default 120, at most 900): a stalled parser
stores the bytes with the text omitted and a note. Both can be set as repository
Variables through the `env:` of `ledger.yml`. `GPAI_CHROMIUM_SANDBOX=0` disables
the renderer sandbox on a host that cannot provide one (never in CI).

## Relocation hunt bounds

`site_hunt.py` scores at most 40 candidates per source (PDF links first), compares
the first 20 000 identity characters of each text, stops scoring after 600 s per
source and says in `reports/hunt-latest.md` what it dropped. A relocation is
written to `relocations.json` only when the best candidate is byte-identical to an
archived version of the target, or is the only candidate at or above 0.98
similarity AND beats every sibling model's summary by 0.002 (summaries of one
provider follow one template and sit at 0.993–0.998 to each other) AND names the
model, by the rule `probe_missing.py` promotes on: a name ending in a number
refuses a following number, so a summary headed "MAI-Image-2.6" is never
MAI-Image-2's (on 7 Sep 2026 it was, at 0.995, before 2.6 was tracked). A document
the registry already tracks for another model is never a candidate. Anything else
is reported for human review. The hunt never crawls `aial.ie` or `archive.org`,
never follows a redirect off the provider's site, and reports
`recovered-at-recorded-location` when the dead URL answers 200 again.
