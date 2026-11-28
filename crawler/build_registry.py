"""Build crawler/sources.json from AIAL's eval metadata + independently verified target URLs.

Usage: python build_registry.py <path-to-aial-repo-clone>

AIAL (aial.ie, Trinity College Dublin / ADAPT) publishes per-model eval YAMLs with the
provider's live summary URL, dates, and their write-once archive filename. We seed the
registry from that metadata with attribution, then add direct document URLs verified at
Gate 1 and the Commission's own regulatory baseline documents.

Upstream metadata is hand-written and changes in waves, so the refresh decides
every anomaly for the one model it concerns and writes the rest of the registry:
a tracked source is never dropped (its committed entry is carried forward), a
document is never filed under two models (the source that held it keeps it), and
a new model whose only document is disputed is held out. Everything held back is
listed in reports/registry-anomalies.json with the date it was first seen; the
exit status is 2 on the day something new is held back, 0 otherwise.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

# Display names normalized to the provider's official form (AIAL metadata uses
# spaced variants; microsoft.ai uses hyphenated names).
MODEL_NAME_OVERRIDES = {
    "MAI Code 1 Flash": "MAI-Code-1-Flash",
    "MAI Code 1.1 Flash": "MAI-Code-1.1-Flash",
    "MAI Cyber 1 Flash": "MAI-Cyber-1-Flash",
    "MAI Image 2": "MAI-Image-2",
    "MAI Image 2.5": "MAI-Image-2.5",
    "MAI Thinking 1": "MAI-Thinking-1",
    # AIAL's 26 Oct 2026 header correction dropped the version; xAI's document is
    # titled for "Grok Voice Think Fast 2.0", and the name is also what keeps the
    # model on the id its captures live under (read 28 Nov 2026)
    "Grok Voice Think Fast": "Grok Voice Think Fast 2.0",
}

AIAL_SITE = "https://aial.ie/research/gpai-training-transparency/"
# AIAL's framework pages: the rubric, the weightings and the grade boundaries that
# turn a percentage into a letter. Without them a score cannot be read as a grade,
# so they are part of the evidence, not background reading.
AIAL_METHOD_PAGES = [
    ("methodology", "Scoring framework, weightings and the grade boundary table"),
    ("detailed-overview", "AIAL's cross-model analysis of the summaries they grade"),
    ("recommendations", "AIAL's recommendations to providers and regulators"),
]
AIAL_EVAL_RAW = ("https://raw.githubusercontent.com/AIAccountabilityLab/"
                 "gpai-training-transparency/main/evals/")
AIAL_ARCHIVE_BASE = "https://aial.ie/research/gpai-training-transparency/archive/"
AIAL_EVAL_BASE = "https://aial.ie/research/gpai-training-transparency/evals/"

# URLs dropped from AIAL metadata: mechanically dead links (expired pre-signed URLs,
# login-gated repos, hosts that never serve this crawler the document) and dead links
# whose content has a verified successor tracked in EXTRA_TARGETS. A dead link with no
# known successor stays in the registry so its recurring error event remains the
# record of continued absence.
DROP_URL_PREFIXES = (
    # Cohere: pre-signed URL (expired); document now captured via derived_targets.py
    "https://fdr-prod-docs-files-public.s3",
    # Bria: Drive URL dead since 11 Aug 2026; content relocated to bria.ai/eu-policy
    # (see reports/2026-08-17-bria-relocation.md)
    "https://drive.google.com/file/d/13BhHQhd7vcDArPmpBrl_b2FpdBqkYU4n",
    # Apertus 1.5: HF repo is login-gated (HTTP 401); public copy tracked in
    # EXTRA_TARGETS from the provider's apertus-legal GitHub repo
    "https://huggingface.co/swiss-ai/Apertus-v1.5-70B",
    # (MAI Code 1.1 Flash's upper-case .PDF spelling was dropped here while
    # microsoft.ai served the same bytes at .pdf. Since 11 Nov 2026 only the .PDF
    # address answers - byte-identical, relocated by the hunt on 16 Nov - so AIAL's
    # link is the tracked target again.)
    # Mistral AI moved its five summaries from legal.cms.mistral.ai/assets/ to
    # legal.mistral.ai/documents/. The old addresses have answered 404 since
    # 11 Sep 2026; each new one serves bytes identical to the last capture of the
    # old one (verified 13 Sep 2026). Successors tracked in EXTRA_TARGETS.
    "https://legal.cms.mistral.ai/assets/36afc281-be9c-4cd0-9763-81cc19540895",  # Ministral 3 14B
    "https://legal.cms.mistral.ai/assets/17f1f22e-3971-47af-bb1f-d857f389f0f9",  # Ministral 3 8B
    "https://legal.cms.mistral.ai/assets/a46dbe23-1c74-4dae-8a16-ace1f9bdb995",  # Ministral 3 3B
    "https://legal.cms.mistral.ai/assets/591fbf77-10ba-4aa8-bfe4-ef299c1f024b",  # Mistral Large 3
    "https://legal.cms.mistral.ai/assets/5f6ed10f-4320-41b2-9f76-d6718533c744",  # Mistral Small 4
    # Hosts that never hand this crawler the document, so the fetch would fail on
    # every sweep while saying nothing about the document itself; AIAL's archived
    # copy carries the model instead (both verified 13 Sep 2026):
    # - OpenLLM France: the summaries sit in a File Browser web app that answers
    #   every file address with the same HTML application shell
    "https://dl.labs.linagora.com/files/models/OpenLLM-France/AI_Act_summaries/",
    # - Tencent Hy3: the EdgeOne edge answers HTTP 567 with a challenge page
    "https://hy.tencent.ai/legal/Hy3-Training-Data-Summary-20260820.pdf",
    # - Midjourney: its help centre has answered automated clients with a
    #   Cloudflare challenge (HTTP 403) since 25 Oct 2026, from both networks this
    #   project checks from (verified 28 Nov 2026); the article was captured on
    #   13 Sep 2026, and AIAL's archived copy carries the model
    "https://docs.midjourney.com/hc/en-us/articles/48067080311309-Public-Summary-of-Training-Content",
)

# Corrections to AIAL metadata bugs; drop each override once the upstream eval YAML
# is fixed. Empty is the healthy state.
#
# Retired 29 Aug 2026: muse-spark.yaml used to name Gemini_2026_07_21.pdf (Google's
# document) as Muse Spark's archived copy, so we pinned the correct file by hand.
# AIAL fixed it on 18 Aug and now names Muse_Spark_2026_08_18.pdf — verified before
# dropping the pin: that file is titled "Public Summary of Training Content",
# names Muse Spark, is version V3 (the pinned one was V2), and is byte-identical
# to the V3 we captured from Meta directly.
ARCHIVE_FILE_OVERRIDES: dict = {}

# Providers that publish the summary as in-page web content rather than a document
# file. Their rendered-page captures ARE the document versions (the site classifies
# on this flag), not watch surfaces.
INPAGE_DOC_URLS = {
    "https://bria.ai/eu-policy",
    "https://www.domyn.com/summary-of-training-data/domyn-large",
    "https://huggingface.co/spaces/hfmlsoc/smollm3-eu-data-transparency",
}

# JS-heavy pages that serve only an app shell to plain HTTP clients: capture the
# rendered DOM via headless Chromium (capture.fetch_rendered). Matched by URL prefix.
RENDER_URL_PREFIXES = (
    "https://bria.ai/eu-policy",
    "https://trust.anthropic.com/",
    "https://transparency.meta.com/",
    "https://bfl.ai/transparency",
    "https://thinkingmachines.ai/training-data-documentation",
    "https://huggingface.co/spaces/hfmlsoc/smollm3-eu-data-transparency",
    "https://www.domyn.com/summary-of-training-data/",
    "https://docs.cohere.com/docs/command-a-plus",
)


TRACKING_PARAMS = ("msockid", "fbclid", "gclid", "utm_source", "utm_medium",
                   "utm_campaign", "utm_term", "utm_content")


def normalize_url(url: str) -> str:
    url = url.strip()
    # strip analytics/tracking params: they are operator-session artifacts, not part
    # of the canonical document location, and would be baked into evidence records
    if "?" in url:
        base, _, qs = url.partition("?")
        kept = [kv for kv in qs.split("&")
                if kv.split("=")[0].lower() not in TRACKING_PARAMS]
        url = base + ("?" + "&".join(kept) if kept else "")
    if url and not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    # HF /blob/ pages are HTML viewers; /resolve/ serves the document itself
    if "huggingface.co/" in url and "/blob/" in url:
        url = url.replace("/blob/", "/resolve/")
    # so are GitHub's: tracked as-is, a viewer page mints a version whenever
    # GitHub's own page furniture changes (AIAL began linking Apertus 1.5's summary
    # this way on 19 Oct 2026); raw.githubusercontent.com serves the file
    gh = re.match(r"^https://github\.com/([^/?#]+)/([^/?#]+)/blob/([^?#]+)$", url)
    if gh:
        url = f"https://raw.githubusercontent.com/{gh.group(1)}/{gh.group(2)}/{gh.group(3)}"
    return url

# Manually verified direct document URLs, added when AIAL's link differs
# (e.g. AIAL links a portal/hub; these point at the document itself).
# Provider-objection flags (docs/runbooks.md): source id -> short public reason.
# A restricted source's version pages publish structured facts + provenance only —
# no document bytes, no extracted text. Registry rebuilds preserve the flag because
# it lives here, not in the generated sources.json.
RESTRICTED_SOURCES = {}

EXTRA_TARGETS = {
    "gpt-5-6-luna": [
        ("provider-live", "https://cdn.openai.com/pdf/gpt-5-6-luna-eu-ai-act-public-summary-of-training-content.pdf"),
    ],
    # (gemini-3-pro's hand-verified address was dropped 28 Nov 2026: Google renamed
    # the file on 13 Oct; relocations.json carries the byte-identical successor.)
    "grok-4-5": [
        ("provider-live", "https://media.x.ai/v1/website/public-summary-of-training-content-for-grok-4.5_8jul2026.docx-fc25014a.pdf"),
    ],
    "nova-2-lite": [
        ("provider-live", "https://docs.aws.amazon.com/ai/responsible-ai/nova-2-lite/samples/nova-2-lite-training-data-summary.zip"),
        ("provider-page", "https://docs.aws.amazon.com/ai/responsible-ai/nova-2-lite/overview.html"),
    ],
    "phi-4": [
        ("provider-live", "https://huggingface.co/microsoft/phi-4/raw/main/data_summary_card.md"),
    ],
    # Found by this project 11 Aug 2026; AIAL has since adopted both URLs (their
    # metadata now carries them) — kept as fallbacks. GPT Image 2 is
    # filed under the product name "ChatGPT Images 2.0"; MAI Cyber's file breaks
    # Microsoft's naming pattern ("-Data-Card.pdf" vs "-Data-Summary.pdf").
    "gpt-image-2": [
        ("provider-live", "https://cdn.openai.com/pdf/chatgpt-images-2-0-eu-ai-act-public-summary-of-training-content.pdf"),
    ],
    "mai-cyber-1-flash": [
        ("provider-live", "https://microsoft.ai/pdf/MAI-Cyber-1-Flash-Data-Card.pdf"),
    ],
    # (mai-code-1-1-flash's .pdf address, found by this project's hunt on 17 Aug
    # 2026, has answered 404 since 11 Nov; see DROP_URL_PREFIXES.)
    # Locations verified by manual browser check, 17 Aug 2026:
    "bria": [
        ("provider-live", "https://bria.ai/eu-policy"),
    ],
    "command-a-plus": [
        ("provider-page", "https://docs.cohere.com/docs/command-a-plus"),
    ],
    "apertus-1-5": [
        ("provider-live", "https://raw.githubusercontent.com/swiss-ai/apertus-legal/main/apertus_1.5/Apertus_1_5_EU_Public_Summary.pdf"),
        ("cop-doc", "https://raw.githubusercontent.com/swiss-ai/apertus-legal/main/apertus_1.5/Apertus_1_5_EU_Code_of_Practice.pdf"),
    ],
    # Direct document URLs mined from rendered page DOMs, 17 Aug 2026:
    "inkling": [
        ("provider-live", "https://thinkingmachines.ai/documents/inkling-public-summary-training-content.pdf"),
    ],
    "inkling-small": [
        ("provider-live", "https://thinkingmachines.ai/documents/inkling-small-public-summary-training-content.pdf"),
    ],
    "flux-3": [
        # content-addressed CDN file linked from bfl.ai/transparency (URL changes on
        # re-upload; the rendered page watch catches the link swap)
        ("provider-live", "https://cdn.sanity.io/files/2gpum2i6/production/f9dbcc8cc160256d7102a365f42be4ae33286c3c.pdf"),
    ],
    "fibo": [
        ("provider-live", "https://drive.google.com/uc?export=download&id=1z3JFPBQCRKdj5F-Qfgp4TaNITWcMZtOi"),
    ],
    # Mistral AI's new document addresses (see DROP_URL_PREFIXES), 13 Sep 2026.
    # Since AIAL's 17 Nov 2026 "org links" pass their metadata links each model's
    # AI-governance page instead: a model-lifecycle overview that does not itself
    # carry the summary (read 28 Nov 2026), so it is tracked as the page, not the
    # document.
    "ministral-3-14b": [
        ("provider-live", "https://legal.mistral.ai/documents/Ministral%203%20-%2014B%20-%20Public%20Summary%20of%20Training%20Content.docx.pdf"),
        ("provider-page", "https://legal.mistral.ai/ai-governance/models/ministral-3-14b"),
    ],
    "ministral-3-8b": [
        ("provider-live", "https://legal.mistral.ai/documents/Ministral%203%20-%208B%20-%20Public%20Summary%20of%20Training%20Content.docx.pdf"),
        ("provider-page", "https://legal.mistral.ai/ai-governance/models/ministral-3-8b"),
    ],
    "ministral-3-3b": [
        ("provider-live", "https://legal.mistral.ai/documents/Ministral%203%20-%203B%20-%20Public%20Summary%20of%20Training%20Content.docx.pdf"),
        ("provider-page", "https://legal.mistral.ai/ai-governance/models/ministral-3-3b"),
    ],
    "mistral-large-3": [
        ("provider-live", "https://legal.mistral.ai/documents/Mistral%20Large%203%20-%20Public%20Summary%20of%20Training%20Content.docx.pdf"),
        ("provider-page", "https://legal.mistral.ai/ai-governance/models/mistral-large-3"),
    ],
    "mistral-small-4": [
        ("provider-live", "https://legal.mistral.ai/documents/Mistral%20Small%204%20-%20Public%20Summary%20of%20Training%20Content.docx.pdf"),
        ("provider-page", "https://legal.mistral.ai/ai-governance/models/mistral-small-4"),
    ],
}

# Tier-0 model-universe discovery: catalog pages watched so a NEW MODEL from a
# tracked provider, or a NEW PROVIDER self-declaring GPAI status, surfaces as a
# change event here without depending on AIAL noticing it first. A change on one of
# these pages feeds the weekly hunts (HUNTING.md).
CATALOG_SOURCES = [
    ("openai/model-catalog", "OpenAI", "Model catalog (developer docs)",
     "https://developers.openai.com/api/docs/models"),
    ("anthropic/model-catalog", "Anthropic", "Model catalog (developer docs)",
     "https://platform.claude.com/docs/en/about-claude/models/overview"),
    ("mistral-ai/model-catalog", "Mistral AI", "AI-governance model list",
     "https://legal.mistral.ai/ai-governance/models"),
    ("cohere/model-catalog", "Cohere", "Model catalog (developer docs)",
     "https://docs.cohere.com/docs/models"),
    ("xai/model-catalog", "xAI", "Model catalog (developer docs)",
     "https://docs.x.ai/developers/models"),
    ("microsoft/model-catalog", "Microsoft", "MAI models index",
     "https://microsoft.ai/models/"),
]

# Regulatory baseline + discovery feeds, independent of any provider.
STANDALONE_SOURCES = [
    {
        "id": "eu-commission/explanatory-notice-and-template",
        "provider": "European Commission",
        "model": "Explanatory Notice + Template C(2025) 8311 final",
        "status": "regulatory",
        "note": "The Commission's official template and explanatory notice that every "
                "provider summary must follow — archived because summaries are judged "
                "against it, and so template changes are themselves on the record. One "
                "capture uses the German regulator BNetzA's official mirror of the "
                "original July 2025 issue (C(2025) 5235) for reissue comparison.",
        "targets": [
            {"kind": "regulatory", "url": "https://ec.europa.eu/newsroom/dae/redirection/document/118480",
             "note": "Official Notice+Template PDF (EN), as served by the EC library page"},
            {"kind": "regulatory", "url": "https://ec.europa.eu/newsroom/dae/redirection/document/118578",
             "note": "Official editable Template DOC"},
            {"kind": "regulatory", "url": "https://www.bundesnetzagentur.de/DE/Fachthemen/Digitales/KI/_functions/EU-Template.pdf?__blob=publicationFile&v=2",
             "note": "BNetzA mirror of the original C(2025) 5235 final of 24.7.2025 (for reissue diffing)"},
        ],
    },
    {
        "id": "eu-commission/template-pages",
        "provider": "European Commission",
        "model": "Template library + FAQ pages",
        "status": "watch",
        "note": "The Commission pages that distribute the official template. Monitored "
                "because a template revision, or the launch of the online form / central "
                "registry the Commission has said it aims to provide, would appear here "
                "first.",
        "targets": [
            {"kind": "watch-page", "url": "https://digital-strategy.ec.europa.eu/en/library/explanatory-notice-and-template-public-summary-training-content-general-purpose-ai-models",
             "note": "Watch: online-form/registry launch would appear here first"},
            {"kind": "watch-page", "url": "https://digital-strategy.ec.europa.eu/en/faqs/template-general-purpose-ai-model-providers-summarise-their-training-content",
             "note": "Commission FAQ on the template"},
        ],
    },
    # microsoft/mai-thinking-1 and microsoft/mai-code-1-1-flash were standalone
    # entries while AIAL did not track them (both found by this project's Tier-3
    # hunt on 17 Aug 2026; the Thinking summary through the /pdf/ filename
    # convention, before the model page linked it). AIAL added evaluations of both
    # on 10-11 Sep 2026, so the AIAL-derived sources now carry them, same ids.
    {
        "id": "microsoft/mai-voice-2",
        "provider": "Microsoft",
        "model": "MAI-Voice-2",
        "status": "missing",
        "targets": [],
        "note": "on microsoft.ai/models index by 17 Aug 2026 with no training-content "
                "summary found; absent from AIAL metadata",
    },
    {
        "id": "microsoft/mai-transcribe-1-5",
        "provider": "Microsoft",
        "model": "MAI-Transcribe-1.5",
        "status": "missing",
        "targets": [],
        "note": "on microsoft.ai/models index by 17 Aug 2026 with no training-content "
                "summary found; absent from AIAL metadata",
    },
    {
        "id": "google/transparency-bucket",
        "provider": "Google",
        "model": "Transparency-report file store (watched for summary drops)",
        "note": "Google serves its Art. 53 summaries as PDFs from this public storage "
                "location. Its machine-readable file listing is captured so a new or "
                "replaced summary file shows up as a change here before anything links "
                "to it.",
        "status": "watch",
        "targets": [
            {"kind": "watch-page",
             "url": "https://storage.googleapis.com/transparencyreport?prefix=report-downloads/",
             "note": "anonymous XML object listing of the bucket serving Google's "
                     "Art. 53 summaries — new summary PDFs appear here as new objects"},
        ],
    },
    # meta/muse-glimmer was a standalone entry while AIAL did not track the model
    # (found by this project 17 Aug 2026). AIAL added its own eval on 18 Aug, so the
    # AIAL-derived source now carries it; meta_hub.py keys captures on the same
    # source id, so nothing changes on the capture side.
    {
        "id": "anthropic/trust-center-bundle",
        "provider": "Anthropic",
        "model": "Anthropic trust-center bundle",
        "status": "watch",
        "targets": [],
        "note": "The bulk download publicly offered on trust.anthropic.com "
                "('Download all documents'). It contains Anthropic's Art. 53(1)(d) "
                "training-data summaries for 7 Claude models in 6 documents (Opus 4.7, "
                "Opus 4.8, Opus 5, Sonnet 5, Mythos Preview, and Mythos 5 + Fable 5 "
                "jointly), alongside their other public trust documents. Captured on a "
                "stable key so the rotating download token never mints versions; inner "
                "per-file SHA-256s give per-document change tracking.",
    },
    {
        "id": "aial/tracker",
        "provider": "AI Accountability Lab (AIAL)",
        "model": "GPAI Training Transparency tracker",
        "status": "watch",
        "note": "AIAL (AI Accountability Lab, Trinity College Dublin) maintains the "
                "tracker whose metadata seeds this ledger's model list and document "
                "locations. Their pages are archived here so this ledger's provenance "
                "chain includes its own upstream source.",
        "targets": [
            {"kind": "watch-page", "url": "https://aial.ie/research/gpai-training-transparency/list_summaries",
             "note": "Discovery feed: new summaries and archive links appear here"},
            {"kind": "watch-page", "url": "https://aial.ie/research/gpai-training-transparency/",
             "note": "Tracker main page (graded/missing counts)"},
        ] + [
            {"kind": "aial-method", "url": AIAL_SITE + p, "note": note}
            for p, note in AIAL_METHOD_PAGES
        ],
    },
]


def slugify(stem: str) -> str:
    return stem.lower().replace("_", "-").replace(".", "-").replace(" ", "-")


def org_slug(org: str) -> str:
    return slugify(org.strip()) or "unknown"


def _alnum(s: str) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


# One organisation, two spellings. AIAL's newer files write "Meta AI" and
# "Mistral" where the older ones, and every committed source id, use "Meta" and
# "Mistral AI"; left alone, one provider forks into two provider slugs.
ORG_ALIASES = {"Meta AI": "Meta", "Mistral": "Mistral AI"}

# Eval files whose name cannot give the right slug, keyed on the stem exactly as
# AIAL writes it: renames the prefix rule in eval_slug() cannot map back (pinned to
# the slug the model was first tracked under, where its captures live), and files
# whose name contradicts everything inside them (a source id is a permanent address).
EVAL_FILE_SLUGS = {
    "openai-gpt5.4-nano": "gpt-5-4-nano",            # was gpt-5-4-nano.yaml
    "openai-gpt-image2": "gpt-image-2",              # was gpt-image-2.yaml
    "cyfragolvpl_pllum": "pllum",                    # was pllum.yaml
    "cyfragolvpl_pllum-instruct": "pllum-instruct",  # new; named like its sibling
    # model name, summary link and archived copy all say Phi-3.5 Vision Instruct
    # (AIAL's 14 Sep 2026 rename put the organisation in front of the same stem)
    "microsoft-phi-3.5-reasoning": "phi-3-5-vision-instruct",
    # (bytedance-seedance-5.0pro -> seedream-5-0-pro lapsed on 26 Oct 2026: AIAL
    # renamed the file bytedance-seedream-5.0pro.yaml, which the identity rule maps.)
}

# A second AIAL evaluation file of a model already built from another file. It is
# skipped while that source is still built from its own file; if that ever stops,
# the model's committed entry stands and the run reports it, so which file carries
# the model is decided, not inherited.
# Empty since 16 Sep 2026: AIAL's rename pass deleted veo-3.1.yaml outright, and
# deleted grok-voice-think-fast-2.yaml while keeping the twin whose header is
# wrong, which now carries the model on its own (see MISLABELLED_EVAL_HEADERS).
DUPLICATE_EVAL_FILES = {}

# AIAL evaluation files whose link this project has read and found to be ANOTHER
# model's document: (the link as read, why). Left out while that link stands, as
# following it would publish the document as this model's summary; a changed link
# takes the file in again, with a note to drop the entry.
MISATTRIBUTED_EVAL_FILES = {
    "nvidia-nemotron3.5.yaml": (
        "https://developer.download.nvidia.com/assets/nemo/docs/public-summary-of-training-content-for-nvidia-nemotron.pdf",
        "its 'Nemotron 3 and 3.5 Family' entry links NVIDIA's summary for Nemotron "
        "Nano v2 12B VL, the document nvidia-nemotron-nano.yaml links; AIAL's archived "
        "copy under this entry is the same file, and neither names a Nemotron 3 or "
        "3.5 model (read 13 Sep 2026)"),
}

# AIAL evaluation files whose header names another model, where every other field -
# model_link, org_link, public_summary_link, archive_file_name - belongs to the model
# named second: (the header as read, what the file is really about, why). The rewrite
# stands only while the header still reads that way; once AIAL corrects it the file is
# taken at its word again, with a note to drop the entry.
#
# Empty since 28 Nov 2026: AIAL corrected xai-grok-voice-think-fast2.0.yaml's
# "Muse Glimmer / Meta AI" header on 26 Oct (it now reads xAI / Grok Voice Think
# Fast; MODEL_NAME_OVERRIDES restores the version its document carries).
MISLABELLED_EVAL_HEADERS: dict = {}


def eval_slug(stem: str, org: str, model: str) -> str:
    """The slug an eval file contributes to its source id.

    AIAL's newer files carry the organisation in their name (openai-gpt-5.2.yaml
    replaced gpt-5-2.yaml in September 2026). The prefix is dropped, so a renamed
    file keeps its model's id and a new one does not read openai/openai-gpt6 -
    unless the model's own name starts with the organisation (Adobe Firefly,
    Minimax M3), where the prefix is the name. A doubled prefix
    (deepseek-deepseek-v4, for DeepSeek-V4) loses one copy."""
    if stem in EVAL_FILE_SLUGS:
        return EVAL_FILE_SLUGS[stem]
    slug, prefix = slugify(stem), org_slug(org)
    if slug.startswith(prefix + "-"):
        rest = slug[len(prefix) + 1:]
        if (rest == prefix or rest.startswith(prefix + "-")
                or not _alnum(model).startswith(_alnum(org))):
            return rest
    return slug


# AIAL's YAML is written by hand and by tooling in turn. An unquoted date parses as
# a date object (one such value crashed every refresh on 12 and 13 Sep 2026), a
# blank as None, newer files spell a missing value as the string "None", and
# dates arrive as "2026-08-11 08:00:00": a date field carrying a serialiser's
# clock.
_DATE_WITH_CLOCK = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]\d{2}:\d{2}(:\d{2})?$")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return "" if text in ("None", "null") else text


def _date(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = _text(value)
    m = _DATE_WITH_CLOCK.match(text)
    return m.group(1) if m else text


def aial_archive_names(repo: Path):
    """The filenames in AIAL's archive at the checked-out commit, or None when that
    cannot be read. The sweep's clone is sparse and blob-less, but git still has the
    tree, so this costs no network and no checkout."""
    r = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--name-only",
                        "HEAD", "public/archive"], capture_output=True)
    if r.returncode != 0:
        return None
    names = {p.split("/", 2)[2] for p in r.stdout.decode("utf-8", "replace").split("\0")
             if p.startswith("public/archive/")}
    return names or None


# Source ids the operator has deliberately retired (id -> dated reason). A retired
# source is never dropped: the refresh carries its last committed entry forward
# flagged "retired", the sweep stops fetching it, and the site keeps its pages and
# permalinks with a "no longer tracked" note. A tracked id that disappears without
# an entry here is carried forward too (see carry_forward below), so a source is
# never dropped either way; this list is where a deliberate, dated reason lives.
RETIRED_SOURCE_IDS: dict = {
    "black-forest-labs/flux-2": (
        "retired 2026-09-29: the AI Accountability Lab removed its evaluation of the "
        "FLUX.2 family entry that day (the file was reused for another model); the "
        "four FLUX.2 variants it lists separately stay tracked, and no document of "
        "this entry's own had been located"),
}

# Everything the refresh refused to take in, and why, is written here each run.
# The file is committed with the corpus, so a reader can see what the registry is
# holding back without reading the run log.
REGISTRY_ANOMALIES_PATH = (Path(__file__).resolve().parent.parent
                           / "reports" / "registry-anomalies.json")

# Editions a provider's own transparency hub attributes to a model AIAL does not
# list (written by meta_hub.py). The hub is the provider naming its own document,
# so the edition becomes a source; see hub_source().
HUB_EDITIONS_PATH = Path(__file__).parent / "hub_editions.json"

# A document belongs to one model. These are the kinds that ARE the document: the
# provider's own file, or AIAL's archived copy of it. Rendered hub pages several
# models link (Anthropic's trust centre, Meta's transparency hub) are shared by
# design, and overview pages (provider-page) are not the document.
CLAIM_KINDS = ("provider-live", "aial-archive")
# what an AIAL evaluation file contributes, and nothing else does
AIAL_EVAL_TARGET_KINDS = ("aial-eval", "aial-eval-page")
# a target that makes an AIAL-derived source "published"
DOCUMENT_TARGET_KINDS = ("provider-live", "provider-page", "aial-archive")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def doc_key(url: str) -> str:
    """The identity of a document address for the one-document-one-model rule:
    fragment dropped, trailing slash and case folded on the path, query kept."""
    base, sep, query = url.split("#")[0].partition("?")
    return base.rstrip("/").lower() + sep + query


def derive_status(targets) -> str:
    return ("published" if any(t["kind"] in DOCUMENT_TARGET_KINDS for t in targets)
            else "missing")


_REPLACES = re.compile(r"replaces (https?://[^\s)]+)")


def replaced_url(relocation: dict):
    """The address a fingerprint-confirmed relocation supersedes: the structured
    field, or - for entries written before it existed - the one the note names."""
    if relocation.get("replaces"):
        return relocation["replaces"]
    m = _REPLACES.search(relocation.get("note") or "")
    return m.group(1) if m else None


def load_hub_editions(path=None) -> dict:
    p = Path(path) if path else HUB_EDITIONS_PATH
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        print(f"  WARNING: {p.name} is not readable JSON; no hub editions merged")
        return {}
    return data if isinstance(data, dict) else {}


def hub_source(sid: str, rec: dict) -> dict:
    """A source for a document the provider's own hub attributes to a model.

    Meta's transparency hub lists each Article 53 summary as an edition of its
    "EU AI Act Transparency Reports" series, labelled with the model ("2026 - Muse
    Wonder"). That label is the provider attributing its own document, which is the
    attribution this ledger otherwise takes from AIAL; meta_hub.py captures the
    edition under this id. It carries no targets because the hub serves each
    document through a signed, expiring address that only meta_hub.py can mine."""
    provider = rec.get("provider") or "Meta"
    edition, series = rec.get("edition") or rec["model"], rec.get("series") or ""
    return {
        "id": sid, "provider": provider, "model": rec["model"],
        "status": "published", "targets": [],
        "hub": {"series": series, "edition": edition,
                "registered": rec.get("first_seen") or ""},
        "note": (f"{provider}'s transparency hub lists this document as the edition "
                 f"'{edition}'" + (f" of its '{series}' series" if series else "")
                 + " - the provider's own attribution of the summary to this model. "
                 "The model was not in the AI Accountability Lab's metadata when it "
                 f"was registered here ({rec.get('first_seen') or 'date unknown'}). "
                 "The hub serves each document through a signed, expiring address, so "
                 "it is captured on the edition label."),
    }


class Anomalies:
    """What the refresh held back this run. Each one is decided for the model it
    concerns - the rest of the registry is written - and none is silent: every
    entry is printed and written to REGISTRY_ANOMALIES_PATH with the date it was
    first seen, so it is news exactly once."""

    def __init__(self):
        self.items = {}

    def add(self, key: str, kind: str, detail: str, **extra) -> None:
        self.items[key] = {"key": key, "kind": kind, "detail": detail, **extra}
        print(f"  HELD [{kind}] {detail}")

    def write(self, path: Path, head: str) -> list:
        """Write the report; return the keys not in the previous one (new today)."""
        prev = {}
        if path.exists():
            try:
                prev = {a["key"]: a for a in
                        json.loads(path.read_text(encoding="utf-8")).get("anomalies", [])}
            except (ValueError, KeyError, TypeError, AttributeError):
                prev = {}
        today = _today()
        out, new = [], []
        for key in sorted(self.items):
            a = dict(self.items[key])
            a["first_seen"] = prev.get(key, {}).get("first_seen") or today
            if key not in prev:
                new.append(key)
            out.append(a)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"aial_head": head, "anomalies": out}, indent=2,
                                  ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary and out:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write("### Registry: held back from AIAL's metadata\n\n" + "".join(
                    f"- {'**NEW** ' if a['key'] in new else ''}{a['detail']} "
                    f"(since {a['first_seen']})\n" for a in out) + "\n")
        return new


def carry_forward(prev: dict, upstream_names: set, head: str, today: str) -> dict:
    """A tracked source no upstream file built this run, kept rather than dropped.

    Dropping it would unpublish its permalinks; guessing which new file it became
    would risk filing one model's history under another. So the last committed
    entry stands. What AIAL's evaluation file contributed is dropped only when that
    file is demonstrably gone from their tree - those addresses 404 by
    construction - and a source left with nothing to fetch is retired with the
    reason, which the site states on its page."""
    s = json.loads(json.dumps(prev))
    if s.get("retired"):
        return s
    name = Path((s.get("aial") or {}).get("eval_yaml") or "").name
    if name and name not in upstream_names:
        kept = [t for t in s.get("targets", []) if t["kind"] not in AIAL_EVAL_TARGET_KINDS]
        if len(kept) != len(s.get("targets", [])):
            s["targets"] = kept
        # what AIAL's metadata said is kept as history, never presented as their
        # current listing: the site says the model left their registry
        s["aial"].setdefault("left_registry", today)
        if not kept:
            s["retired"] = (f"retired {today}: the AI Accountability Lab's evaluation "
                            f"file {name} is no longer in their repository "
                            f"(AIAL HEAD {head[:7]}), and this ledger tracked no "
                            f"document of its own for the model")
            return s
    s.setdefault("carried_forward", {"since": today})
    return s


def main(aial_repo: str, out_path=None, anomalies_path=None, hub_path=None) -> int:
    """Build the registry. Returns 0, or 2 when the refresh held back something
    it had not held back before (news once: the run reddens that day only)."""
    repo = Path(aial_repo)
    evals = sorted((repo / "evals").glob("*.yaml"))
    if not evals:
        sys.exit(f"no eval YAMLs found under {repo}/evals")

    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    archived = aial_archive_names(repo)
    out = Path(out_path) if out_path else Path(__file__).parent / "sources.json"
    # beside a non-default output (a test, a dry run) both side files live with it
    if anomalies_path is None:
        anomalies_path = (REGISTRY_ANOMALIES_PATH if out_path is None
                          else out.with_name("registry-anomalies.json"))
    anomalies_path = Path(anomalies_path)
    if hub_path is None:
        hub_path = HUB_EDITIONS_PATH if out_path is None else out.with_name("hub_editions.json")
    held = Anomalies()
    today = _today()
    prev_sources = ({s["id"]: s for s in json.loads(out.read_text(encoding="utf-8"))
                     .get("sources", [])} if out.exists() else {})
    prev_targets = {(s["id"], t["url"]) for s in prev_sources.values()
                    for t in s.get("targets", [])}
    # what each tracked AIAL-derived source SAYS it is, for the rename rule below
    prev_by_identity = {}
    for s in prev_sources.values():
        if s.get("aial"):
            key = (_alnum(s.get("provider", "")), _alnum(s.get("model", "")))
            prev_by_identity.setdefault(key, []).append(s["id"])

    built = {}             # source id -> [entries built for it, in file order]
    seen_ids = {}          # source id -> the eval filename that first claimed it
    for path in evals:
        if path.name in DUPLICATE_EVAL_FILES:
            continue           # checked against what the other files built, below
        # One unreadable upstream file must not hold back every other model: it is
        # reported and left out. If it carried a model this registry already
        # tracks, that source is carried forward from the committed registry.
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            print(f"  WARNING: {path.name} is not readable YAML, skipped: {exc}")
            continue
        if not isinstance(raw, dict):
            print(f"  WARNING: {path.name} holds no metadata mapping, skipped")
            continue
        model = _text(raw.get("model_name")) or path.stem
        org = _text(raw.get("organization")) or "unknown"
        mislabelled = MISLABELLED_EVAL_HEADERS.get(path.name)
        if mislabelled:
            header, correct, why = mislabelled
            if (org, model) == header:
                print(f"  read {path.name} as {correct[0]} / {correct[1]}: {why}")
                org, model = correct
            else:
                print(f"  NOTE: {path.name} no longer reads {header[0]} / "
                      f"{header[1]}; drop it from MISLABELLED_EVAL_HEADERS")
        model = MODEL_NAME_OVERRIDES.get(model, model)
        org = ORG_ALIASES.get(org, org)
        summary_link = _text(raw.get("public_summary_link"))
        misattributed = MISATTRIBUTED_EVAL_FILES.get(path.name)
        if misattributed and summary_link == misattributed[0]:
            print(f"  skipped {path.name}: {misattributed[1]}")
            continue
        if misattributed:
            print(f"  NOTE: {path.name} no longer links the document it was held out "
                  f"for, so it is taken in again; drop it from MISATTRIBUTED_EVAL_FILES")
        archive_file = _text(raw.get("archive_file_name"))
        slug = eval_slug(path.stem, org, model)
        archive_file = ARCHIVE_FILE_OVERRIDES.get(slug, archive_file)
        sid = f"{org_slug(org)}/{slug}"
        # AIAL renames eval files in waves (5 files on 10 Sep 2026, 100 on 14 Sep),
        # and the filename is what the id is derived from. A renamed file is
        # recognised by what it SAYS - organisation and model name, the identity the
        # history harvest places evaluations by - and keeps the id its captures live
        # under. Only an unambiguous match counts: exactly one tracked AIAL source
        # with that identity, not already claimed this run. Anything else builds a
        # new id, and the tracked one is carried forward from the committed registry.
        if sid not in prev_sources:
            same = prev_by_identity.get((_alnum(org), _alnum(model)), [])
            if len(same) == 1 and same[0] not in seen_ids:
                print(f"  NOTE: {path.name} builds {sid}, which is not tracked; "
                      f"{org} / {model} is tracked as {same[0]}, which keeps the id")
                sid = same[0]
                slug = sid.split("/", 1)[1]
        # An archived copy AIAL names but its archive does not hold fails on every
        # sweep. A name differing only in case is corrected to the file that exists;
        # an absent one is left out - unless it is already tracked, when its
        # disappearance is the sweep's to record, not the registry's to hide.
        if archive_file and archived is not None and archive_file not in archived:
            same = sorted(n for n in archived if n.lower() == archive_file.lower())
            if len(same) == 1:
                print(f"  NOTE: {path.name} names {archive_file}; AIAL's archive holds {same[0]}")
                archive_file = same[0]
            elif (sid, AIAL_ARCHIVE_BASE + archive_file) not in prev_targets:
                print(f"  NOTE: {path.name} names {archive_file}, which AIAL's archive "
                      f"does not hold; no archive target")
                archive_file = ""

        targets = []
        seen = set()

        def add(kind: str, url: str, note: str = "", *, authoritative=False) -> None:
            if not url:
                return
            if url in seen:
                # An EXTRA_TARGETS entry is a hand-verified classification of a
                # URL AIAL's metadata also names. Dropping it on a URL match kept
                # the derived kind, and the kind drives the gone-wording and the
                # hunt's suppression rule — so an explicit correction was silently
                # discarded (live for nova-2-lite). The explicit one wins.
                if authoritative:
                    for t in targets:
                        if t["url"] == url and t["kind"] != kind:
                            t["kind"] = kind
                            if note:
                                t["note"] = note
                return
            seen.add(url)
            t = {"kind": kind, "url": url, **({"note": note} if note else {})}
            if url.startswith(RENDER_URL_PREFIXES):
                t["render"] = True
            targets.append(t)

        if summary_link:
            normalized = normalize_url(summary_link)
            if not normalized.startswith(DROP_URL_PREFIXES):
                # the note must be literally true: when normalization changed the
                # URL (tracking params stripped, HF viewer rewritten to the
                # direct-download form), say so
                note = ("public_summary_link per AIAL eval metadata"
                        if normalized == summary_link.strip()
                        else "public_summary_link per AIAL eval metadata, "
                             "normalized (tracking tokens stripped; HF and GitHub "
                             "viewer URLs rewritten to the direct-download form)")
                add("provider-live", normalized, note)
        for kind, url in EXTRA_TARGETS.get(slug, []):
            add(kind, url, "manually verified direct URL", authoritative=True)
        if archive_file:
            add("aial-archive", AIAL_ARCHIVE_BASE + archive_file,
                "AIAL write-once snapshot (attribution: aial.ie)")
        # AIAL's own scored evaluation of this summary. Captured as evidence of
        # what they assessed and when: they re-evaluate, and a grade is only
        # recoverable later if it was captured while it stood. This is NOT the
        # provider's document and never counts as one.
        add("aial-eval", AIAL_EVAL_RAW + path.name,
            "AIAL evaluation rubric, scored (attribution: aial.ie; assessment "
            "is AIAL's research, not a legal determination)")
        # The rendered evaluation page. It carries what the YAML alone does not:
        # the letter grade AIAL publishes for this model. The page slug is the
        # eval file's own stem, which is how AIAL builds it.
        add("aial-eval-page", AIAL_SITE + "evals/" + path.stem + "/",
            "AIAL's published evaluation page for this model, carrying the letter "
            "grade (attribution: aial.ie; AIAL's research, not a legal determination)")

        seen_ids.setdefault(sid, path.name)
        built.setdefault(sid, []).append({
            "id": sid,
            "provider": org,
            "model": model,
            # "published" means a document exists at a location this project
            # tracks — not that AIAL happened to archive a copy. Deriving it from
            # archive_file alone rendered "Missing / none located" on pages that
            # were serving the provider's captured, hashed, published PDF,
            # because AIAL names the document in public_summary_link before they
            # snapshot it.
            "status": derive_status(targets),
            "targets": targets,
            "aial": {
                "eval_yaml": f"evals/{path.name}",
                "eval_page": AIAL_EVAL_BASE + path.stem + "/",
                "public_summary_date": _date(raw.get("public_summary_date")),
                "model_publication_date": _date(raw.get("model_publication_date")),
                "evaluation_date": _date(raw.get("evaluation_date")),
                "category": _text(raw.get("category")),
                "archive_file_name": archive_file,
            },
        })

    # Two eval filenames differing only by "." / "_" / " ", or by the organisation
    # prefix eval_slug() drops, collapse to one id - and the second file's history
    # would silently land on the first model. The file that built the id before
    # keeps it; when neither did, nothing decides by file order: both are held out
    # and a tracked id stands as committed.
    sources = []
    for sid, group in built.items():
        if len(group) == 1:
            sources.append(group[0])
            continue
        files = [e["aial"]["eval_yaml"] for e in group]
        own = ((prev_sources.get(sid) or {}).get("aial") or {}).get("eval_yaml")
        winners = [e for e in group if e["aial"]["eval_yaml"] == own]
        if len(winners) == 1:
            sources.append(winners[0])
            outcome = f"{own} built it before and keeps it; the other file is held out"
        else:
            outcome = ("neither built it before, so both are held out"
                       + ("; the committed entry stands" if sid in prev_sources else ""))
        held.add(f"same-id:{sid}", "same-id",
                 f"{', '.join(files)} map to the one source id {sid}: {outcome}",
                 id=sid, files=files)

    # a declared duplicate is skipped while its model is still built from its own
    # file; once it is not, that model is carried forward below rather than lost
    for name, (dup_of, why) in DUPLICATE_EVAL_FILES.items():
        if not (repo / "evals" / name).exists():
            print(f"  NOTE: {name} is no longer upstream; drop it from DUPLICATE_EVAL_FILES")
        elif dup_of not in seen_ids:
            held.add(f"duplicate-orphaned:{name}", "duplicate-orphaned",
                     f"{name} is declared a duplicate of {dup_of}, but no other eval "
                     f"file builds {dup_of} any more: decide which file now carries "
                     f"that model ({why})", file=name, id=dup_of)
        else:
            print(f"  skipped {name} ({dup_of} is built from {seen_ids[dup_of]}): {why}")

    # A hand-pin no upstream file answers to is dead config, and dead config is what
    # turned AIAL's 14 Sep 2026 rename into three red sweeps: DUPLICATE_EVAL_FILES
    # still named a file they had deleted, so the refresh refused to build and every
    # sweep ran on a registry addressing files that were gone.
    stems = {p.stem for p in evals}
    names = {p.name for p in evals}
    for stem in EVAL_FILE_SLUGS:
        if stem not in stems:
            print(f"  NOTE: no upstream file is named {stem}.yaml; drop it from "
                  f"EVAL_FILE_SLUGS")
    for pinned, label in ((MISATTRIBUTED_EVAL_FILES, "MISATTRIBUTED_EVAL_FILES"),
                          (MISLABELLED_EVAL_HEADERS, "MISLABELLED_EVAL_HEADERS")):
        for name in pinned:
            if name not in names:
                print(f"  NOTE: {name} is no longer upstream; drop it from {label}")

    aial_ids = {s["id"] for s in sources}
    for cid, prov, label, url in CATALOG_SOURCES:
        sources.append({
            "id": cid, "provider": prov, "model": label, "status": "watch",
            "note": "Model-catalog watch: a new model appearing on this page becomes a "
                    "candidate for the summary hunt, independent of any third-party "
                    "tracker.",
            "targets": [{"kind": "watch-page", "url": url,
                         "note": "provider model catalog (Tier-0 discovery)"}],
        })
    sources.append({
        "id": "eu-commission/gpai-code-of-practice",
        "provider": "European Commission",
        "model": "GPAI Code of Practice page (signatories)",
        "status": "watch",
        "note": "Provider-universe feed: organisations signing the GPAI Code of "
                "Practice self-declare GPAI-provider status. A new signatory here is a "
                "new candidate provider for the hunt, independent of any tracker.",
        "targets": [{"kind": "watch-page",
                     "url": "https://digital-strategy.ec.europa.eu/en/policies/contents-code-gpai",
                     "note": "CoP page incl. signatories (Tier-0 discovery)"}],
    })
    sources.append({
        "id": "osai-index/tracker",
        "provider": "European Open Source AI Index",
        "model": "OSAI index (open-source model releases)",
        "status": "watch",
        "note": "New-entrant feed for open-source GPAI providers (the index AIAL's own "
                "discovery methodology used). Changes here surface new providers and "
                "models for the hunt.",
        "targets": [{"kind": "watch-page", "url": "https://osai-index.eu/",
                     "note": "OSAI index front page (Tier-0 discovery)"}],
    })

    # STANDALONE ids are hand-authored, usually for a model AIAL did not list yet
    # (MAI-Voice-2, MAI-Transcribe-1.5). When AIAL lists it under the same id, its
    # entry is the one used - the id, and so every capture under it, is unchanged -
    # and the standalone entry is reported as dead config rather than refused.
    by_id = {s["id"]: s for s in sources}
    for s in STANDALONE_SOURCES:
        s = json.loads(json.dumps(s))
        if s["id"] in aial_ids:
            known = {t["url"] for t in by_id[s["id"]]["targets"]}
            by_id[s["id"]]["targets"] += [t for t in s.get("targets", [])
                                          if t["url"] not in known]
            print(f"  NOTE: AIAL now lists {s['id']}, also a standalone entry here; "
                  f"the AIAL-derived entry is used - drop it from STANDALONE_SOURCES")
            continue
        if s["id"] in by_id:
            raise SystemExit(f"standalone source id {s['id']} collides with a "
                             f"catalog or feed source id")
        sources.append(s)
        by_id[s["id"]] = s

    # documents a provider's own hub attributes to a model AIAL does not list
    for sid, rec in sorted(load_hub_editions(hub_path).items()):
        if not isinstance(rec, dict) or not rec.get("model"):
            print(f"  WARNING: hub edition {sid} has no model name, skipped")
            continue
        if sid in by_id:
            print(f"  NOTE: {sid} is registered from the hub, and the registry now "
                  f"builds it from {'AIAL' if sid in aial_ids else 'another entry'}; "
                  f"that entry is used")
            continue
        s = hub_source(sid, rec)
        sources.append(s)
        by_id[sid] = s

    for s in sources:
        for t in s.get("targets", []):
            if t["url"] in INPAGE_DOC_URLS:
                t["inpage"] = True

    # merge fingerprint-confirmed relocations found by site_hunt.py — AFTER standalone
    # sources are appended, so a relocation for a standalone id (e.g. a Microsoft or
    # Google source) is not silently dropped. A relocation proves the document moved:
    # the address it replaces is no longer tracked, or it would be fetched - and
    # recorded absent - every day for a document that is demonstrably elsewhere.
    reloc_path = Path(__file__).parent / "relocations.json"
    if reloc_path.exists():
        relocations = json.loads(reloc_path.read_text(encoding="utf-8"))
        by_id = {s["id"]: s for s in sources}
        for sid, relos in relocations.items():
            s = by_id.get(sid)
            if not s:
                print(f"  WARNING: relocation for unknown source id {sid}")
                continue
            for r in relos:
                old = replaced_url(r)
                if old and old != r["url"]:
                    before = len(s["targets"])
                    s["targets"] = [t for t in s["targets"] if t["url"] != old]
                    if len(s["targets"]) != before:
                        print(f"  NOTE: {sid}: {old} is superseded by the relocation "
                              f"to {r['url']}")
                if r["url"] not in {t["url"] for t in s["targets"]}:
                    s["targets"].append({"kind": r["kind"], "url": r["url"],
                                         "note": r["note"]})
                    if s["status"] == "missing":
                        s["status"] = "published"

    # merge documents found by probe_missing.py — the same contract as relocations:
    # it only ever ADDS a provider-live target it fetched, whose text carries the
    # Art. 53(1)(d) template and names the model, and which is not already held for
    # another model. The sweep then captures it with a hash and a timestamp proof
    # before the site asserts anything about it.
    disc_path = Path(__file__).parent / "discovered.json"
    if disc_path.exists():
        discovered = json.loads(disc_path.read_text(encoding="utf-8"))
        by_id = {s["id"]: s for s in sources}
        for sid, found in discovered.items():
            s = by_id.get(sid)
            if not s:
                print(f"  WARNING: discovered document for unknown source id {sid}")
                continue
            for d in found:
                if d["url"] not in {t["url"] for t in s["targets"]}:
                    s["targets"].append({"kind": d.get("kind", "provider-live"),
                                         "url": d["url"], "note": d["note"]})
                    if s["status"] == "missing":
                        s["status"] = "published"

    # merge what the operator approved in the decision queue (crawler/decisions.py).
    # An approval says "track this", nothing more: the sweep still fetches the
    # document and stores it with a hash and a proof before the site asserts
    # anything. A rejection is kept so the candidate is never proposed again.
    dec_path = Path(__file__).parent / "decisions.json"
    if dec_path.exists():
        by_id = {s["id"]: s for s in sources}
        for _k, d in sorted(json.loads(dec_path.read_text(encoding="utf-8")).items()):
            if d.get("decision") != "approve" or not d.get("url"):
                continue
            sid = d.get("id")
            if not sid:
                print("  WARNING: approved candidate without a source id, skipped")
                continue
            note = (f"approved by the operator on {str(d.get('at'))[:10]}"
                    + (f" ({d['note']})" if d.get("note") else ""))
            s = by_id.get(sid)
            if s is None:
                s = {"id": sid, "provider": d.get("provider") or sid.split("/")[0],
                     "model": d.get("model") or sid.split("/", 1)[-1],
                     "status": "missing", "targets": []}
                sources.append(s)
                by_id[sid] = s
            if d["url"] not in {t["url"] for t in s["targets"]}:
                s["targets"].append({"kind": d.get("kind", "provider-live"),
                                     "url": d["url"], "note": note})
                if s["status"] == "missing" and d.get("kind", "provider-live") \
                        in ("provider-live", "provider-page"):
                    s["status"] = "published"

    # annotate flags LAST so relocation-merged and standalone targets get them too
    for s in sources:
        for t in s.get("targets", []):
            if t["url"].startswith(RENDER_URL_PREFIXES):
                t["render"] = True
            if t["url"] in INPAGE_DOC_URLS:
                t["inpage"] = True

    new_ids = {s["id"] for s in sources}
    for rid, reason in RETIRED_SOURCE_IDS.items():
        if rid in new_ids:
            for s in sources:
                if s["id"] == rid:
                    s["retired"] = reason
        elif rid in prev_sources:
            carried = json.loads(json.dumps(prev_sources[rid]))
            carried["retired"] = reason
            carried.pop("carried_forward", None)
            gone = Path((carried.get("aial") or {}).get("eval_yaml") or "").name
            if gone and gone not in names:
                carried["aial"].setdefault("left_registry", today)
            sources.append(carried)
            new_ids.add(rid)

    # Never drop a tracked source: an upstream rename or removal would otherwise
    # unpublish that model's permalinks. Its committed entry is carried forward and
    # the run reports it; on 14 Sep and 29 Sep 2026 refusing the whole write here
    # instead froze the registry for every model, and the site with it, for weeks.
    for rid in sorted(set(prev_sources) - new_ids):
        s = carry_forward(prev_sources[rid], names, head, today)
        sources.append(s)
        new_ids.add(rid)
        if s.get("retired") and not prev_sources[rid].get("retired"):
            detail = (f"{rid} is no longer built by any AIAL file and had nothing "
                      f"else to track: retired ({s['retired']})")
        elif s.get("retired"):
            continue                       # retired before: nothing new to say
        else:
            detail = (f"{rid} is no longer built by any AIAL file: its committed "
                      f"entry is carried forward" + (
                          "; if a new file is this model renamed, map it with "
                          "EVAL_FILE_SLUGS" if s.get("aial") else ""))
        held.add(f"carried-forward:{rid}", "carried-forward", detail, id=rid)

    # One document, one model. Two sources claiming one document file means one of
    # them presents another model's filing as its own: a relocation attached
    # MAI-Image-2.6's summary to MAI-Image-2 on 7 Sep 2026, an AIAL file headed
    # "Muse Glimmer / Meta AI" linked xAI's Grok document, and on 26 Oct 2026 AIAL's
    # Phi 4 Reasoning Vision 15B file named Phi-4 Reasoning's archived copy as its own.
    # The source that held the document in the committed registry keeps it. Any
    # other claimant loses that target; a tracked source left with no document of
    # its own stands as committed, and a new one is held out until the conflict is
    # gone, so nothing is ever published as another model's filing, or as missing
    # while AIAL names a summary for it. Run last, over everything - carried-forward
    # entries included - and repeated until nothing changes, because restoring a
    # committed entry can bring back a document someone else now claims. Retired
    # sources are history, never fetched, and take no part.
    prev_claims = {}
    for s in prev_sources.values():
        if s.get("retired"):
            continue
        for t in s.get("targets", []):
            if t["kind"] in CLAIM_KINDS and not t.get("render"):
                prev_claims.setdefault(doc_key(t["url"]), set()).add(s["id"])
    for _round in range(6):
        claims = {}
        for s in sources:
            if s.get("retired"):
                continue
            for t in s.get("targets", []):
                if t["kind"] in CLAIM_KINDS and not t.get("render"):
                    claims.setdefault(doc_key(t["url"]), []).append((s, t))
        conflicts = {k: h for k, h in claims.items() if len({s["id"] for s, _t in h}) > 1}
        if not conflicts:
            break
        lost = {}              # source id -> the disputed targets it gives up
        for key, holders in sorted(conflicts.items()):
            ids = sorted({s["id"] for s, _t in holders})
            incumbent = prev_claims.get(key, set()) & set(ids)
            keeper = next(iter(incumbent)) if len(incumbent) == 1 else None
            for s, t in holders:
                if s["id"] != keeper:
                    lost.setdefault(s["id"], []).append(t)
            held.add(f"shared-document:{key}", "shared-document",
                     f"{key} is claimed by {', '.join(ids)}: "
                     + (f"{keeper} held it before and keeps it" if keeper else
                        "no claimant held it before, so none takes it"),
                     url=key, ids=ids, kept_by=keeper)
        dropped = set()
        for sid, gone in lost.items():
            idx = next(i for i, x in enumerate(sources) if x["id"] == sid)
            s = sources[idx]
            s["targets"] = [t for t in s["targets"] if not any(t is g for g in gone)]
            if s.get("aial") and any(t["kind"] == "aial-archive" for t in gone):
                s["aial"]["archive_file_name"] = ""
            if any(t["kind"] in DOCUMENT_TARGET_KINDS for t in s["targets"]):
                if s.get("aial"):
                    s["status"] = derive_status(s["targets"])
            elif sid in prev_sources and not s.get("carried_forward"):
                print(f"  NOTE: {sid} keeps its committed entry: without the disputed "
                      f"document it would have none of its own")
                sources[idx] = carry_forward(prev_sources[sid], names, head, today)
            elif sid not in prev_sources:
                dropped.add(sid)
        sources = [s for s in sources if s["id"] not in dropped]
    else:
        sys.exit("refusing to write a registry whose document claims do not settle")

    # provider objections apply to every source however it entered the list
    # (AIAL-derived, catalog, standalone, watch, carried forward); an id that
    # matches nothing would silently not restrict anything, so it fails closed
    known = {s["id"] for s in sources}
    unknown = sorted(set(RESTRICTED_SOURCES) - known)
    if unknown:
        sys.exit(f"RESTRICTED_SOURCES names {len(unknown)} unknown source id(s): "
                 f"{', '.join(unknown)} — the restriction would not apply")
    for s in sources:
        if s["id"] in RESTRICTED_SOURCES:
            s["restricted"] = RESTRICTED_SOURCES[s["id"]]

    # the guarantee the carry-forward exists for, checked rather than assumed
    missing = sorted(set(prev_sources) - known)
    if missing:
        sys.exit(f"refusing to write a registry that drops {len(missing)} tracked "
                 f"source id(s): {', '.join(missing[:8])}")
    if len(known) != len(sources):
        sys.exit("refusing to write a registry with a duplicated source id")

    status_counts = {}
    for s in sources:
        status_counts[s["status"]] = status_counts.get(s["status"], 0) + 1
    registry = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": {"aial_repo": "https://github.com/AIAccountabilityLab/gpai-training-transparency",
                 "aial_head": head},
        "counts": {**status_counts, "total": len(sources)},
        "sources": sources,
    }
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"wrote {out} — {status_counts} total={len(sources)}; sha256={digest[:16]}…")
    for s in sources:
        if s["status"] == "missing" and not s.get("retired"):
            print(f"  MISSING: {s['provider']}: {s['model']}")
    new = held.write(anomalies_path, head)
    if held.items:
        print(f"held back: {len(held.items)} item(s), {len(new)} new today — "
              f"see {anomalies_path.name}")
    return 2 if new else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
