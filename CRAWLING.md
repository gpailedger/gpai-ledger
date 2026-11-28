# Crawling & politeness policy

The GPAI Ledger is a low-volume, public-interest archive of regulatory disclosures.
It fetches with an identified User-Agent that carries a contact address
(`GPAI-Ledger/0.1 (…; contact: …)`), so any operator can see who we are and reach us.

## Two tiers, two policies

**1. Registry targets (the daily sweep).** Each is a single-URL GET of a specific
compliance document or its listing page, fetched at most once per day, throttled
(≥1.5 s between requests, ≥6 s between Wayback saves). These are documents providers
are legally required to publish "in a clearly visible and accessible manner"
(Art. 53(1)(d)); we retrieve them as any reader would. We do not gate these on
robots.txt, but we:
- send conditional GETs (`If-None-Match`/`If-Modified-Since` from the prior capture)
  so unchanged documents cost the origin a 304, not a re-download (one hash-verified
  full fetch per URL per week);
- honor HTTP 429 / `Retry-After` and back off;
- do not retry permanent 4xx;
- cap every response body (60 MB), reject decompression bombs, and bound the time
  spent parsing any document;
- honor any provider opt-out request (email the contact address) — a provider that
  objects is switched to structured-facts treatment: the registry entry gets a
  `restricted` flag, after which the site publishes hashes, sizes, and provenance
  metadata but not the document bytes or extracted text (see docs/runbooks.md).

**2. Relocation hunt (`site_hunt.py`, weekly).** When a document's recorded URL has
failed on consecutive sweeps, a bounded breadth-first crawl of the *provider's own
domain* looks for it at a new location. This is broader, so it is more conservative:
- hard caps: ≤120 pages and ≤300 total requests per domain per run, one request at a
  time with a ≥1 s delay after every fetch;
- confined to the provider's own site (exact host or subdomain, HTTPS only) — it never
  follows a link or redirect off-domain, and never crawls third-party document hosts
  (Drive, HuggingFace/Google/Sanity CDNs). One exception, which is a listing read,
  not a crawl: when the dead address is in an object-store bucket the provider
  publishes from (Google's transparency-report bucket), the hunt reads that bucket's
  public listing under the same directory prefix — at most five listing pages — and
  fetches only objects whose size equals a version already held, accepting only a
  byte-identical one;
- fetches a candidate only to fingerprint it against the document we already hold; a
  match is registered, everything else is discarded.

**3. The evaluation record (`harvest_eval_history.py`, daily).** The AI
Accountability Lab grades these summaries and revises the grades in place, so a
once-a-day look at their files loses every intermediate state, and a renamed or
deleted evaluation disappears entirely.

Their website is served from `public/` in their public repository, so the record
is read from the **GitHub API** rather than from their server: the evaluation
files, the rendered pages, and `conf/config.json`
— the scoring model itself. This is not a workaround, it is the better source.
It carries what the live site cannot: models and grade rounds since removed,
provider documents since deleted, and the state of each file at the commit that
introduced it, at an address that can never change. A routine run costs a few
dozen API calls to github.com, and a state already held is never fetched again.

What that means for their server: **we do not need to crawl aial.ie to get the
data.** The live-site targets remain because a capture from their own address
records what was published there, which a repository read cannot attest — but if
the Lab would rather we stopped fetching from their host altogether, nothing in
the record would be lost by it, and the contact address in our User-Agent reaches
a human who can say so. Requests to their site are paced, capped per run, and
abandoned for the day after three consecutive failures; a document already held is
never re-requested.

Stated plainly, because this is the paragraph a reader would use to decide whether
to object: **as of 28 November 2026, aial.ie carries 207 of this project's 432 daily
targets** — 125 evaluation pages, 77 archived copies of providers' own documents, 3
framework pages and 2 listing pages; the number grows with the Lab's own list, by
an evaluation page and usually an archived copy per model. Nearly all cost a 304,
but each URL gets one unconditional hash-verified fetch a week (tier 1 above), so a
given day also carries roughly thirty full downloads, spread across the sweep at
the same ≥1.5 s spacing. Storing a
new version additionally submits its hash to the OpenTimestamps calendars, which
are not the origin's servers. If that is more than the Lab wants from us, the
contact address in the User-Agent reaches a human who will reduce it.

Everything captured from AIAL is a third party's own research: it is archived,
hashed and timestamped, and it is **not served on the site or in the dataset**
(the captures remain in the public corpus, so the hashes stay reproducible) — see
the *Rights* section of
the README. Their permission, not a code change, is what would alter that.

If a provider asks us to reduce or stop either activity, we comply. The contact
address in the User-Agent is monitored for exactly this.

## What we never do

We also do not publish another organisation's research because we happened to
crawl it. Third-party evaluations are archived so a revised score stays recoverable,
and published only as facts about the file — size, hash, timestamp proof — unless
the rights holder agrees otherwise.

No authentication bypass, no paywalled or login-gated content (a gated summary is
recorded as gated — itself a compliance-relevant fact — not circumvented), no
high-frequency polling, no distributed crawling. The entire sweep is a few hundred
requests per day from a single scheduled job.
