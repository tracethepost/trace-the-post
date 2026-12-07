"""
Trace the Post — test-version scoring engine (v4 checklist).

Implements the approved v4 checklist
(Source_Provenance_Signal_Checklist_DRAFT_v4.md) as code. No AI in v1:
deterministic checks run automatically; judgment signals are supplied as
structured inputs (the caller — a person, or a later fetch/verification
step — says whether the evidence is there, with a note saying why).

Two separate scores, per layer:
  Layer A — likely origin (any country)
  Layer B — propaganda techniques (the manipulation itself)
Thresholds (unchanged since v2): 0-2 Low, 3-5 Medium, 6+ High, per layer.
Generic account signals (C1-C3) fold into Layer A only, capped at 4 points.

What the engine decides on its own (Dec 6, 2026 rebuild — the "front
door" now works from the pasted post text, not a questionnaire):
  - URL extraction: every link in the pasted text is pulled out
    automatically and run through the A4 state-media match.
  - Language: A1 (Cyrillic / Russian) and A2 (CJK / Chinese) from the
    text itself.
  - A7 known accounts: the account name is checked against a small
    curated list of official accounts (embassies and state-media outlets).
    A match fires A7 — but never on a non-match, and never on the same
    fact as an A4 link (an outlet account linking to its own outlet is
    one fact, so A7 stays silent and a note says so).
  - Domain age (A8): registration dates can be looked up live via RDAP
    (https://rdap.org, stdlib urllib, ~5s timeout). A lookup that fails
    or times out is "not verifiable", never a guess.
  - B1 loaded wording: a small curated word list is scanned and the
    matched words are shown. B1 fires on its own when two or more
    DISTINCT loaded words or phrases match — one match alone is only a
    pre-flag, and a reader can still confirm it, or uncheck it when the
    app counted it and they disagree.
  - A5 (verbatim wording match) stays a manual confirm: there is no
    corpus to match against automatically.
  - Screenshots: the app can read the words out of a screenshot via
    OCR (OCR.space free API — see ocr_extract_text) and score that
    text like pasted text. The report says so in plain words and shows
    the text it read, so the reader can correct it. Uploaded images
    are processed in memory only and never saved.
  - Fact-checking (Dec 7, 2026): the engine pulls the checkable claims
    out of the post text (numbers, dates, quotes, named entities,
    causal claims, "X said Y") and looks each one up against published
    fact-checkers via the Google Fact Check Tools API (see
    search_fact_checks / check_claims). A verdict in the report always
    comes from a named fact-checker, with a link — the engine never
    calls a post true or false on its own. No match means "no
    fact-check found", and with no API key the report lists the claims
    with a link to check each one yourself.

What the engine does NOT do (by design, per the v4 notes):
  - It does not prove origin or intent. Nothing here proves anything; the
    report lists which signals fired and lets the reader judge.
  - It does not look up IP addresses (platforms don't expose them).
  - It does not scrape, and it never fetches a post URL. It works on the
    text the user pastes in, plus values the user confirms. It does not
    fetch images from a post URL either — a screenshot has to be
    uploaded by the reader.
  - A5 (verbatim wording match) is a manual input: the caller must have
    compared the text against published operation-report wording and applies
    the hand-test held-out rule (a match counts only against a source other
    than the post's own source). Sharing a phrase, slogan, or narrative
    theme does NOT fire A5.
  - B2/B3/B4/B5/B6 are manual inputs: they need reading the post and, for
    B2/B5, checking claims and media against outside sources.

Input schema (JSON) — see README.md and the --example flag.
Output: fired signals with points and reasons, Layer A / Layer B totals
and labels, C contribution, not-checkable notes, and the v4-style report
text (Layer B first, Layer A as supporting context, never a flat yes/no).
The report ends with "How this was checked" — a plain-language account
of every check the engine ran, so each conclusion is traceable to a check
the reader can read about right there.

Status: test version, Dec 6, 2026. UNVALIDATED against the 40 hand-scored
posts — the test dataset build was stopped Nov 30, 2026, so the engine has
only logic tests (see test_trace_the_post.py), not a validation run.
Known limits carried over from v4: A8 is a candidate (one documented fire);
A4's state-media list is conservative (InfoBRICS / operation-run fake
outlets are NOT on it — that ambiguity is unresolved); C3's ratio
thresholds are engine defaults, not checklist wording.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date

# ---------------------------------------------------------------------------
# Rubric (v4, approved Nov 30, 2026)
# ---------------------------------------------------------------------------

POINTS = {
    "A1": 3, "A2": 3, "A3": 3, "A4": 3, "A5": 3, "A6": 2, "A7": 3, "A8": 2,
    "B1": 3, "B2": 3, "B3": 3, "B4": 2, "B5": 2, "B6": 3,
    "C1": 2, "C2": 1, "C3": 1,
}

# C-signals fold into Layer A only, capped at this many points. Note: the
# C-signals sum to at most 4 anyway (2+1+1), so the cap can never bind;
# it is implemented because the checklist states it.
C_CAP = 4

LOW_MAX = 2        # 0-2 Low
MEDIUM_MAX = 5     # 3-5 Medium, 6+ High


def label(total):
    """Threshold label for a layer total."""
    if total <= LOW_MAX:
        return "Low"
    if total <= MEDIUM_MAX:
        return "Medium"
    return "High"


# ---------------------------------------------------------------------------
# Deterministic detectors
# ---------------------------------------------------------------------------

# Cyrillic (U+0400-U+04FF) and CJK Unified Ideographs (U+4E00-U+9FFF).
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_CJK = re.compile(r"[\u4e00-\u9fff]")

# State-media / state-linked domains for A4. Conservative by design: only
# outlets the checklist names or that are unambiguous state media. NOT on
# this list (deliberately, matching the hand scores): InfoBRICS and
# operation-run fake outlets such as rrn.media — whether "state-linked"
# covers them is unresolved, and the engine does not guess.
STATE_MEDIA_DOMAINS = {
    # Russia
    "rt.com", "sputniknews.com", "sputnik.by", "ria.ru", "tass.com",
    "tass.ru",
    # China
    "xinhuanet.com", "news.cn", "cgtn.com", "globaltimes.cn",
    "people.com.cn", "cctv.com", "chinadaily.com.cn",
    # Iran
    "presstv.ir", "tasnimnews.com", "mehrnews.com",
    # Others (state media, other countries)
    "aljazeera.com",  # Qatar-funded; see note in README
    "trtworld.com",   # Turkiye state broadcaster
}

# Platform domains: never count as a "linked domain" for A8.
PLATFORM_DOMAINS = {
    "facebook.com", "instagram.com", "x.com", "twitter.com",
    "youtube.com", "youtu.be", "tiktok.com", "telegram.org", "t.me",
    "gab.com", "gettr.com", "threads.net",
}

# Account types that can fire A7 (identified official state account).
A7_ACCOUNT_TYPES = {"embassy", "state_media_outlet", "government_official"}

# C3 engine defaults (the checklist does not give numbers): "tiny follower
# count with a huge following" is followers <= 20 AND following >= 100 AND
# following >= 5x followers. The generic-name prong needs no numbers.
C3_TINY_FOLLOWERS = 20
C3_HUGE_FOLLOWING = 100
C3_FOLLOWING_RATIO = 5


# ---------------------------------------------------------------------------
# Automatic extraction from the pasted text (Dec 6, 2026 front-door rebuild)
# ---------------------------------------------------------------------------

# Common top-level domains accepted for bare-domain extraction (a bare
# "word.tld" in pasted text only counts as a link when the TLD is one of
# these — this keeps "report.pdf" or "version 2.0" from becoming links).
# Full http(s):// URLs are always extracted, whatever their TLD.
_COMMON_TLDS = {
    "com", "org", "net", "io", "co", "me", "info", "news", "media", "tv",
    "ru", "by", "cn", "ir", "ua", "kz", "am", "ge", "az", "tr", "sa",
    "eg", "in", "pk", "uk", "us", "de", "fr", "es", "it", "nl", "be",
    "ch", "at", "pl", "au", "ca", "br", "mx", "za", "ng", "ke",
}

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![\w@/-])(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)*\.([a-z]{2,}))"
    r"(?:/[^\s\"'<>]*)?",
    re.IGNORECASE)


def extract_urls(text):
    """Pull every linked domain out of pasted post text.

    Returns a list of normalized domains, in order, deduplicated. Full
    http(s):// URLs are always taken; bare domains count only when they
    start with www. or their TLD is in _COMMON_TLDS (so "report.pdf"
    is not a link). Email addresses are excluded (a domain preceded by
    "@" is not a link). Platform domains are NOT excluded here — A4/A8
    apply their own rules to them.
    """
    found = []
    seen = set()

    def _add(domain):
        d = _normalize_domain(domain)
        if d and d not in seen:
            seen.add(d)
            found.append(d)

    for m in _URL_RE.finditer(text or ""):
        _add(m.group(0))
    for m in _BARE_DOMAIN_RE.finditer(text or ""):
        domain, tld = m.group(1), m.group(2).lower()
        if m.group(0).lower().startswith("www.") or tld in _COMMON_TLDS:
            _add(domain)
    return found


# B1 loaded-framing: a small curated list of loaded words and phrases.
# One distinct match is only a pre-flag — it is shown to the reader and
# B1 fires only if they confirm it. Two or more DISTINCT matches fire
# B1 on their own (see score_post). The list is deliberately narrow:
# words that are loaded when aimed at people or groups, not ordinary
# reporting words. ("Criminal", "terrorist", "invasion", "breaking" and
# the like are left out — they can be factual in real reporting.)
LOADED_WORDS = [
    "traitor", "treason", "scum", "evil", "disgusting",
    "despicable", "hoax", "scam", "liar", "brainwashed",
    "sheeple", "wake up", "they don't want you to know", "rigged",
    "invader", "disgrace", "shameful", "pathetic", "sickening",
    "outrageous", "enemy of the people", "fake news", "deep state",
    "globalist", "corrupt",
    "bombshell", "explosive", "shocking", "they're hiding",
    "ignore this",
]

# Singular entries only; the pattern allows an optional trailing "s"
# ("traitor" matches "traitor" and "traitors").
_LOADED_RES = [
    (word, re.compile(r"\b" + re.escape(word) + r"s?\b", re.IGNORECASE))
    for word in LOADED_WORDS
]


def detect_b1_preflag(text):
    """Scan for loaded wording. Returns the matched words, in order of
    first appearance, deduplicated. One match is a pre-flag only — B1
    fires on it only when the user confirms. Two or more distinct
    matches fire B1 on their own (the rule lives in score_post)."""
    matched = []
    for word, pattern in _LOADED_RES:
        if pattern.search(text or "") and word not in matched:
            matched.append(word)
    return matched


# Known official accounts for A7 auto-match. Keys are the outlet as it
# appears in an account name; values are (account type, domains that
# identify the outlet). An embassy match is a word in the name; an outlet
# match is the outlet's name as a whole word/phrase in the name.
# Government officials have no reliable name pattern, so they are not
# auto-matched — they stay a manual input.
KNOWN_STATE_OUTLETS = {
    "rt": ("state_media_outlet", {"rt.com"}),
    "sputnik": ("state_media_outlet", {"sputniknews.com", "sputnik.by"}),
    "xinhua": ("state_media_outlet", {"xinhuanet.com", "news.cn"}),
    "cgtn": ("state_media_outlet", {"cgtn.com"}),
    "press tv": ("state_media_outlet", {"presstv.ir"}),
    "presstv": ("state_media_outlet", {"presstv.ir"}),
    "tass": ("state_media_outlet", {"tass.com", "tass.ru"}),
    "ria novosti": ("state_media_outlet", {"ria.ru"}),
    "ria": ("state_media_outlet", {"ria.ru"}),
    "global times": ("state_media_outlet", {"globaltimes.cn"}),
    "globaltimes": ("state_media_outlet", {"globaltimes.cn"}),
    "people's daily": ("state_media_outlet", {"people.com.cn"}),
    "peoples daily": ("state_media_outlet", {"people.com.cn"}),
    "people daily": ("state_media_outlet", {"people.com.cn"}),
    "cctv": ("state_media_outlet", {"cctv.com"}),
    "china daily": ("state_media_outlet", {"chinadaily.com.cn"}),
    "tasnim": ("state_media_outlet", {"tasnimnews.com"}),
    "mehr": ("state_media_outlet", {"mehrnews.com"}),
    "al jazeera": ("state_media_outlet", {"aljazeera.com"}),
    "aljazeera": ("state_media_outlet", {"aljazeera.com"}),
    "trt world": ("state_media_outlet", {"trtworld.com"}),
    "trtworld": ("state_media_outlet", {"trtworld.com"}),
}


def _normalize_account_name(name):
    """Lowercase, strip a leading @, split camelCase, collapse
    punctuation to spaces. "RussianEmbassy" -> "russian embassy"."""
    n = (name or "").strip().lstrip("@")
    n = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n)
    n = n.lower()
    n = re.sub(r"[^a-z0-9']+", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def detect_a7_auto(account_name):
    """Match an account name against known official accounts.

    Returns (account_type, outlet_key, evidence) or None. "embassy"
    matches as a whole word in the name; outlets match as a whole
    word/phrase. Never fires on a non-match — an unmatched name is
    simply not identified, and the report says so.
    """
    normalized = _normalize_account_name(account_name)
    if not normalized:
        return None
    if re.search(r"\bembassy\b", normalized):
        return ("embassy", None,
                "account name contains 'embassy' (%s)" % (account_name or "").strip())
    for outlet, (account_type, _domains) in KNOWN_STATE_OUTLETS.items():
        if re.search(r"\b" + re.escape(outlet) + r"\b", normalized):
            return (account_type, outlet,
                    "account name matches state-media outlet %s (%s)"
                    % (outlet, (account_name or "").strip()))
    return None


# ---------------------------------------------------------------------------
# Domain-age lookup via RDAP (public registry data, stdlib only)
# ---------------------------------------------------------------------------

RDAP_TIMEOUT_SECONDS = 5
RDAP_MAX_LOOKUPS_PER_POST = 5


def rdap_registration_date(domain, urlopen=None):
    """Look up a domain's registration date via RDAP (https://rdap.org).

    Returns the registration date as an ISO "YYYY-MM-DD" string, or None
    when the date cannot be found (domain not registered, no RDAP record,
    lookup failed, or timed out). Never guesses. `urlopen` is injectable
    for tests; defaults to urllib.request.urlopen.
    """
    opener = urlopen or urllib.request.urlopen
    url = "https://rdap.org/domain/%s" % _normalize_domain(domain)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "TraceThePost/1.0"})
        with opener(request, timeout=RDAP_TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except Exception:
        return None
    try:
        for event in data.get("events", []) or []:
            if event.get("eventAction") == "registration":
                return str(event.get("eventDate", ""))[:10] or None
    except (AttributeError, TypeError):
        return None
    return None


def enrich_links_with_rdap(links, post_date, lookup=None):
    """Fill in missing registration dates on a link list via RDAP.

    Links that already have a date are untouched. Links with no date get
    one RDAP lookup each (at most RDAP_MAX_LOOKUPS_PER_POST per post, and
    only when a post date is given — without it, a domain's age cannot
    be scored anyway). A failed lookup leaves the date as None, which
    detect_a8 reports as "not verifiable", never a guess. Returns the
    (new) link list. `lookup` is an injectable rdap_registration_date
    for tests; defaults to the live one.
    """
    lookup = lookup or rdap_registration_date
    enriched = []
    lookups_done = 0
    for link in links or []:
        if isinstance(link, str):
            link = {"domain": link, "registered": None}
        else:
            link = dict(link)
        domain = _normalize_domain(link.get("domain", ""))
        if (not link.get("registered") and domain
                and domain not in PLATFORM_DOMAINS
                and post_date and lookups_done < RDAP_MAX_LOOKUPS_PER_POST):
            lookups_done += 1
            found = lookup(domain)
            if found:
                link["registered"] = found
        enriched.append(link)
    return enriched


# ---------------------------------------------------------------------------
# Screenshot OCR (OCR.space free API)
# ---------------------------------------------------------------------------
#
# Verified Dec 7, 2026 from https://ocr.space/ocrapi: the free plan is
# 25,000 requests/month, 500 requests/day per IP, 1 MB file-size limit.
# Endpoint: POST https://api.ocr.space/parse/image. A free API key is
# available by registering; the page documents "helloworld" as the demo
# key for its samples. The app uses OCR_SPACE_API_KEY when set and falls
# back to that public demo key, so local testing works without a key. No
# private key is ever hardcoded.
#
# Uploaded images are processed in memory only and sent to OCR.space for
# text extraction; the app never saves them to disk.

OCR_SPACE_URL = "https://api.ocr.space/parse/image"
OCR_SPACE_DEMO_KEY = "helloworld"
OCR_TIMEOUT_SECONDS = 30
OCR_FREE_MAX_BYTES = 1_000_000  # free-plan file-size limit
OCR_TARGET_MAX_BYTES = 950_000  # aim just under the limit after shrinking


def ocr_api_key():
    """API key for OCR.space: OCR_SPACE_API_KEY when set, otherwise the
    public demo key OCR.space documents for its samples. Never a private
    key."""
    return os.environ.get("OCR_SPACE_API_KEY") or OCR_SPACE_DEMO_KEY


def _image_content_type(filename):
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "webp": "image/webp",
        "bmp": "image/bmp",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(ext, "image/png")


def _with_jpg_extension(filename):
    base = (filename or "screenshot").rsplit(".", 1)[0] or "screenshot"
    return base + ".jpg"


def _multipart_body(fields, file_field, filename, file_bytes, file_type):
    """Minimal multipart/form-data body (stdlib only). `fields` is a list
    of (name, value) form fields; the file goes in `file_field`."""
    boundary = "----TraceThePost" + uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(
            b"--" + boundary.encode() + b"\r\n"
            b'Content-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
            % (name.encode(), value.encode()))
    parts.append(
        b"--" + boundary.encode() + b"\r\n"
        b'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
        b"Content-Type: %s\r\n\r\n" % (file_field.encode(),
                                        filename.encode(),
                                        file_type.encode())
        + file_bytes + b"\r\n")
    parts.append(b"--" + boundary.encode() + b"--\r\n")
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def ocr_extract_text(image_bytes, filename="screenshot.png",
                     urlopen=None, api_key=None,
                     timeout=OCR_TIMEOUT_SECONDS):
    """Read the words out of an image via the OCR.space free API.

    Returns (text, error): text is the extracted text (stripped), or ""
    when nothing could be read; error is None on success, otherwise a
    plain-language reason ("The OCR service could not be reached.",
    "The OCR service could not read that image.", "No readable text was
    found in the image."). Never guesses, never scores nothing silently
    — the caller shows the error and falls back to asking the reader to
    type the text. `urlopen` is injectable for tests; defaults to
    urllib.request.urlopen.
    """
    opener = urlopen or urllib.request.urlopen
    key = api_key if api_key is not None else ocr_api_key()
    fields = [
        ("apikey", key),
        ("language", "auto"),
        ("scale", "true"),
        ("OCREngine", "2"),
        ("isOverlayRequired", "false"),
    ]
    body, content_type = _multipart_body(
        fields, "file", filename, image_bytes, _image_content_type(filename))
    request = urllib.request.Request(
        OCR_SPACE_URL, data=body,
        headers={"Content-Type": content_type, "apikey": key,
                 "User-Agent": "TraceThePost/1.0"},
        method="POST")
    try:
        with opener(request, timeout=timeout) as response:
            data = json.load(response)
    except Exception:
        return "", "The OCR service could not be reached."
    if not isinstance(data, dict):
        return "", "The OCR service returned a reply the app could not read."
    if data.get("IsErroredOnProcessing") or data.get("ErrorMessage"):
        return "", "The OCR service could not read that image (%s)." % (
            data.get("ErrorMessage") or "no reason given")
    texts = []
    for result in data.get("ParsedResults") or []:
        if isinstance(result, dict):
            piece = (result.get("ParsedText") or "").strip()
            if piece:
                texts.append(piece)
    text = "\n".join(texts).strip()
    if not text:
        return "", "No readable text was found in the image."
    return text, None


def prepare_image_for_ocr(image_bytes, filename="screenshot.png"):
    """Shrink an image to fit the OCR.space free plan's 1 MB limit.

    Returns (bytes, filename, note). Images already under the limit are
    returned unchanged. Larger ones are downscaled and re-encoded as
    JPEG (Pillow). If Pillow is unavailable, or the bytes are not an
    image at all, raises ValueError — the caller rejects the upload
    with a plain message. Never writes to disk.
    """
    if len(image_bytes) <= OCR_TARGET_MAX_BYTES:
        return image_bytes, filename, ""
    try:
        from PIL import Image
    except ImportError:
        raise ValueError(
            "that image is over the free OCR service's 1 MB limit")
    import io
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image.load()
    except Exception:
        raise ValueError("that file could not be read as an image")
    for max_side, quality in ((2000, 85), (1600, 80), (1200, 75)):
        candidate = image.copy()
        candidate.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        candidate.convert("RGB").save(buffer, format="JPEG", quality=quality)
        data = buffer.getvalue()
        if len(data) <= OCR_TARGET_MAX_BYTES:
            return data, _with_jpg_extension(filename), (
                "resized to fit the free OCR service's 1 MB limit")
    raise ValueError(
        "that image is too large for the free OCR service even after shrinking")


# ---------------------------------------------------------------------------
# Fact-checking (Google Fact Check Tools API)
# ---------------------------------------------------------------------------
#
# Verified Dec 7, 2026 from the API docs: the Google Fact Check Tools
# API is free with a Google Cloud API key. Endpoint:
#   GET https://factchecktools.googleapis.com/v1alpha1/claims:search
# with the key as the `key` query parameter, `query` (required),
# `languageCode`, and `pageSize`. The response holds claims (claimant,
# claimDate) each with claimReview entries (publisher name/site, title,
# textualRating, url). Reported free quota is ~10,000 queries/day.
# No key is bundled — the app reads FACTCHECK_API_KEY from the
# environment. Without a key, no live lookup runs: the report lists
# the claims with a one-click link to Google Fact Check Explorer for
# each one instead.
#
# Design rule, agreed Dec 7, 2026: a verdict in the report always comes
# from a published fact-checker, shown with the fact-checker's name and
# a link. The app never stamps "true" or "false" on its own. No match
# means "no fact-check found" — honest, not a failure.

FACTCHECK_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
FACTCHECK_EXPLORER_URL = "https://toolbox.google.com/factcheck/explorer/search/"
FACTCHECK_TIMEOUT_SECONDS = 10
FACTCHECK_MAX_CLAIMS = 5
FACTCHECK_MAX_REVIEWS = 3


def factcheck_api_key():
    """API key for Google Fact Check Tools: FACTCHECK_API_KEY when set,
    otherwise None (no live lookups — the report falls back to search
    links). No public demo key exists for this API, so there is no
    fallback key here."""
    return os.environ.get("FACTCHECK_API_KEY") or None


def factcheck_explorer_link(claim):
    """One-click link to Google Fact Check Explorer for a claim — a link
    the reader clicks, not scraping."""
    return FACTCHECK_EXPLORER_URL + urllib.parse.quote(claim)


# --- Claim extraction (rules-based, stdlib only) ---

# Abbreviation-aware sentence splitting: a period after "vs.", "Dr.",
# "U.S.", "e.g." and the like is not a sentence end. A newline always
# is. A single capital letter is treated as an initial ("J. Smith").
# (Trade-off: a sentence that genuinely ends on an abbreviation, e.g.
# "...in the U.S. She left.", will not split there — a rare merge is
# better than routinely chopping quotes in two at "vs.".)
_ABBREVIATIONS = frozenset({
    "vs", "v", "dr", "mr", "mrs", "ms", "st", "jr", "sr", "fig",
    "approx", "dept", "est", "inc", "ltd", "mt", "gen", "gov", "rep",
    "sen", "vol", "pp", "ed", "al", "u.s", "e.g", "i.e", "etc",
    "ph.d", "m.d",
})
_SENTENCE_BOUNDARY = re.compile(r"([.!?]+[\"'”’)]*)\s+|(\n+)")


def _split_sentences(text):
    """Split text into sentences without splitting after an abbreviation
    or an initial. Returns the pieces in order."""
    text = text or ""
    pieces = []
    start = 0
    for m in _SENTENCE_BOUNDARY.finditer(text):
        if m.group(2) is not None:
            pieces.append(text[start:m.start()])
            start = m.end()
            continue
        before = text[:m.start(1)].rstrip()
        token = before.split()[-1].rstrip(".").lower() if before.split() else ""
        if token in _ABBREVIATIONS or re.fullmatch(r"[A-Z]", token or ""):
            continue  # abbreviation or initial — not a sentence end
        pieces.append(text[start:m.end(1)])
        start = m.end()
    pieces.append(text[start:])
    return pieces

# Keep-signals: a sentence is a checkable claim when it has at least one
# of these — a number, a year/date, a quoted phrase, a causal claim, a
# speech verb ("X said Y"), a named entity, or a statistic word.
_CLAIM_NUMBER = re.compile(r"[\d%]")
_CLAIM_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_CLAIM_CAUSAL = re.compile(
    r"\b(?:causes?|caused|leads?\s+to|because|due\s+to|results?\s+in|"
    r"triggered|blamed?|responsible\s+for)\b", re.IGNORECASE)
_CLAIM_SPEECH = re.compile(
    r"\b(?:said|says|told|announced|claimed|admitted|reported|warned|"
    r"promised|revealed|confirmed|denied|stated|declared)\b", re.IGNORECASE)
_CLAIM_NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")
_CLAIM_STAT = re.compile(
    r"\b(?:percent|per\s*cent|million|billion|thousand|doubled|tripled|"
    r"increased|decreased)\b", re.IGNORECASE)

# Drop-rules: questions, pure slogans, calls to action with no
# checkable content, and opinion-only sentences with no checkable
# content. (A call to action carries no number, date, quote, causal
# claim, speech verb, named entity, or statistic — so the keep-signal
# check below drops it. A sentence that mixes a pointer with a real
# claim, "Read more at [link] — the mayor resigned in 2024", is kept:
# the claim in it is checkable.)
_OPINION_OPENERS = re.compile(
    r"^(?:i think|i believe|in my opinion|i feel|in my view|i reckon|"
    r"i guess)\b", re.IGNORECASE)


def _has_keep_signal(sentence):
    """True when the sentence has something checkable in it."""
    return bool(
        _CLAIM_NUMBER.search(sentence)
        or _CLAIM_YEAR.search(sentence)
        or '"' in sentence or "\u201c" in sentence or "\u201d" in sentence
        or _CLAIM_CAUSAL.search(sentence)
        or _CLAIM_SPEECH.search(sentence)
        or _CLAIM_NAME.search(sentence)
        or _CLAIM_STAT.search(sentence))


def _claim_rank(sentence):
    """Checkability rank: numeric claims first, then dates, then named
    entities, then causal/speech/statistic claims. The weights are
    ordered so a number beats a date beats a name beats a causal or
    speech claim; a claim with several signals outranks one with one.
    """
    rank = 0
    if _CLAIM_NUMBER.search(sentence):
        rank += 8
    if _CLAIM_YEAR.search(sentence):
        rank += 4
    if _CLAIM_NAME.search(sentence):
        rank += 2
    if (_CLAIM_CAUSAL.search(sentence) or _CLAIM_SPEECH.search(sentence)
            or _CLAIM_STAT.search(sentence)):
        rank += 1
    return rank


def extract_claims(text):
    """Pull the checkable factual claims out of post text.

    Splits the text into sentences (abbreviation-aware, so "vs." or
    "Dr." never splits a sentence) and keeps the ones that carry a
    checkable fact — numbers, dates, quotes, named entities, causal
    claims ("X causes Y"), "X said Y". Drops questions, calls to
    action, pure slogans, and opinion-only sentences with no checkable
    content. Returns at most FACTCHECK_MAX_CLAIMS claims — the MOST
    checkable ones, ranked numeric first, then dates, then named
    entities, then causal/speech claims — in original text order,
    deduplicated. Links are stripped first (they are not claims).
    """
    cleaned = _BARE_DOMAIN_RE.sub("", _URL_RE.sub("", text or ""))
    candidates = []  # (original index, sentence, rank)
    seen = set()
    for index, piece in enumerate(_split_sentences(cleaned)):
        sentence = " ".join(piece.split()).strip()
        if not sentence:
            continue
        if sentence.endswith("?"):
            continue  # a question is not a claim
        words = re.findall(r"[A-Za-z']+", sentence)
        if len(words) < 4 and not (
                _CLAIM_NUMBER.search(sentence) and len(words) >= 2):
            continue  # slogan or fragment — unless it is a short
            # numeric list item ("- Asthma: 553% higher"), which is a
            # real checkable claim despite being short
        if not _has_keep_signal(sentence):
            continue  # opinion, slogan, or call to action with nothing checkable
        if _OPINION_OPENERS.match(sentence) and not (
                _CLAIM_NUMBER.search(sentence) or _CLAIM_YEAR.search(sentence)
                or _CLAIM_SPEECH.search(sentence) or _CLAIM_CAUSAL.search(sentence)
                or _CLAIM_NAME.search(sentence)):
            continue  # "I think ..." with no checkable content
        key = sentence.lower()
        if key in seen:
            continue
        seen.add(key)
        candidates.append((index, sentence, _claim_rank(sentence)))
    # Keep the most checkable, in original text order.
    candidates.sort(key=lambda c: (-c[2], c[0]))
    kept = sorted(candidates[:FACTCHECK_MAX_CLAIMS], key=lambda c: c[0])
    return [sentence for _, sentence, _ in kept]


# --- Fact Check Tools API lookup (stdlib urllib) ---

def normalize_factcheck_query(claim):
    """Build the query sent to the Fact Check Tools API from a claim.

    Fact-checkers phrase claims short and plain, so the verbatim post
    text matches poorly: strip surrounding quotes, a leading BREAKING
    label, and list markers ("- ", "• ", "1. "), collapse whitespace,
    and cap at ~120 characters at a word boundary. Only the sent query
    is normalized — the claim shown in the report stays verbatim.
    """
    query = (claim or "").strip()
    query = query.strip("\"'“”‘’").strip()
    query = re.sub(r"^(?:breaking:?(?:\s+|$))+", "", query,
                   flags=re.IGNORECASE)
    query = re.sub(r"^(?:[-•*]\s+|\d+[.)]\s+)", "", query)
    query = " ".join(query.split())
    if len(query) > 120:
        cut = query[:120].rsplit(" ", 1)[0].strip()
        query = cut or query[:120]
    return query


def search_fact_checks(claim, api_key, language="en", urlopen=None):
    """Look one claim up against published fact-checkers.

    Returns {"claim", "query", "claimant", "claim_date", "reviews",
    "error"}. "query" is the normalized query actually sent (see
    normalize_factcheck_query); "claim" is the verbatim claim text.
    Reviews are at most FACTCHECK_MAX_REVIEWS, each with publisher,
    site, title, textualRating, url, reviewDate. No match is an empty
    reviews list with error None — not a failure. Any failure (network,
    bad reply, bad JSON) is a plain-language error, never a raise.
    `urlopen` is injectable for tests; defaults to urllib.request.urlopen.
    """
    opener = urlopen or urllib.request.urlopen
    query = normalize_factcheck_query(claim)
    params = urllib.parse.urlencode({
        "query": query,
        "languageCode": language,
        "pageSize": 3,
        "key": api_key,
    })
    result = {"claim": claim, "query": query, "claimant": None,
              "claim_date": None, "reviews": [], "error": None}
    try:
        request = urllib.request.Request(
            FACTCHECK_URL + "?" + params,
            headers={"User-Agent": "TraceThePost/1.0"})
        with opener(request, timeout=FACTCHECK_TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except Exception:
        result["error"] = "The fact-check service could not be reached."
        return result
    if not isinstance(data, dict):
        result["error"] = ("The fact-check service returned a reply the "
                           "app could not read.")
        return result
    reviews = []
    for item in data.get("claims") or []:
        if not isinstance(item, dict):
            continue
        if result["claimant"] is None:
            result["claimant"] = item.get("claimant")
            result["claim_date"] = item.get("claimDate")
        for review in item.get("claimReview") or []:
            if not isinstance(review, dict):
                continue
            publisher = review.get("publisher") or {}
            reviews.append({
                "publisher": (publisher.get("name") or publisher.get("site")
                              or "A fact-checker"),
                "site": publisher.get("site") or "",
                "title": review.get("title") or "",
                "textualRating": review.get("textualRating") or "",
                "url": review.get("url") or "",
                "reviewDate": review.get("reviewDate") or "",
            })
            if len(reviews) >= FACTCHECK_MAX_REVIEWS:
                break
        if len(reviews) >= FACTCHECK_MAX_REVIEWS:
            break
    result["reviews"] = reviews
    return result


def check_claims(text, api_key=None, search_fn=None):
    """Check the post's claims against published fact-checkers.

    Returns {"claims": [...], "checked_live": bool}. Each claim entry
    has the claim, a status, any reviews found, and a one-click search
    link. Statuses: "checked" (a fact-checker has ruled on it — the
    verdict and link are in reviews), "no fact-check found", "not
    checked" (no API key — the reader checks the link themselves), or
    "error" (the lookup failed — the link is the fallback). `search_fn`
    is injectable for tests; defaults to search_fact_checks.
    """
    search = search_fn or search_fact_checks
    checked = []
    for claim in extract_claims(text):
        entry = {"claim": claim, "status": "not checked", "reviews": [],
                 "search_url": factcheck_explorer_link(claim), "note": ""}
        if api_key:
            found = search(claim, api_key)
            if found.get("error"):
                entry["status"] = "error"
                entry["note"] = found["error"]
            elif found.get("reviews"):
                entry["status"] = "checked"
                entry["reviews"] = found["reviews"]
                entry["claimant"] = found.get("claimant")
                entry["claim_date"] = found.get("claim_date")
            else:
                entry["status"] = "no fact-check found"
        checked.append(entry)
    return {"claims": checked, "checked_live": bool(api_key)}


def build_factcheck_section(factcheck):
    """Report section: "What the sources say".

    Per claim: the claim, then what a published fact-checker said about
    it (publisher, verdict, link) — or "no fact-check found", or "not
    checked" with a search link. The explainer line says plainly that
    verdicts come from published fact-checkers, never from the app.
    """
    lines = []
    lines.append("WHAT THE SOURCES SAY")
    lines.append("Any verdict below comes from a published fact-checker, "
                 "not from this app. The app only looked each claim up and "
                 "shows what the fact-checker said, with a link so you can "
                 "read it yourself. The app never calls a post true or "
                 "false on its own.")
    claims = (factcheck or {}).get("claims") or []
    if not claims:
        lines.append("No checkable claims were found in this post — it is "
                     "mostly opinion, slogans, or questions, so there was "
                     "nothing to look up.")
        return "\n".join(lines)
    for entry in claims:
        lines.append("")
        lines.append('Claim: "%s"' % entry["claim"])
        status = entry.get("status")
        if status == "checked":
            for review in entry.get("reviews") or []:
                rating = review.get("textualRating") or "no rating given"
                lines.append('  Found: %s — "%s" — rated "%s" (%s)'
                             % (review.get("publisher") or "A fact-checker",
                                review.get("title") or "fact-check",
                                rating, review.get("url") or ""))
        elif status == "no fact-check found":
            lines.append("  No fact-check found: no published fact-checker "
                         "has checked this claim yet. That does not mean it "
                         "is true or false — only that nobody has checked it.")
        elif status == "error":
            lines.append("  The fact-check lookup failed (%s). Check it "
                         "yourself: %s"
                         % (entry.get("note") or "no reason given",
                            entry.get("search_url") or ""))
        else:  # not checked — no API key
            lines.append("  Not checked: the app has no fact-check key set "
                         "up, so it could not look this up. Check it "
                         "yourself: %s" % entry.get("search_url") or "")
    return "\n".join(lines)


def _normalize_domain(domain):
    """Lowercase, strip scheme/www/port/path — 'https://WWW.RT.com/x' -> 'rt.com'."""
    d = (domain or "").strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = d.split("/")[0].split("?")[0].split("#")[0]
    d = d.split(":")[0]
    if d.startswith("www."):
        d = d[4:]
    return d


def _domain_matches(domain, listed):
    """True if domain is the listed domain or a subdomain of it."""
    return domain == listed or domain.endswith("." + listed)


def detect_a1(text, bio, original_language):
    """A1: Russian language or Cyrillic in the post or bio (3)."""
    combined = (text or "") + " " + (bio or "")
    if (original_language or "").lower() in ("ru", "rus", "russian"):
        return True, "original language is Russian"
    if _CYRILLIC.search(combined):
        return True, "Cyrillic script present in post/bio text"
    return False, ""


def detect_a2(text, bio, original_language):
    """A2: Simplified Chinese in the post or bio (3).

    Limitation: from a short text the engine cannot reliably tell
    Simplified from Traditional Chinese, so CJK script presence (or a
    Chinese original language) fires A2, and the report notes the
    distinction was not verified.
    """
    combined = (text or "") + " " + (bio or "")
    if (original_language or "").lower() in ("zh", "zho", "chinese", "cmn"):
        return True, "original language is Chinese"
    if _CJK.search(combined):
        return True, "Chinese characters present in post/bio text (Simplified vs Traditional not distinguished)"
    return False, ""


def detect_a4(links):
    """A4: links to state-media or state-linked outlets (3).

    Returns (fired, [matched domains]). A link in the post — not the
    account posting it (see A7).
    """
    matched = []
    for link in links or []:
        d = _normalize_domain(link.get("domain", "") if isinstance(link, dict) else link)
        if not d:
            continue
        for listed in STATE_MEDIA_DOMAINS:
            if _domain_matches(d, listed):
                matched.append(d)
                break
    return (len(matched) > 0), matched


def months_between(start, end):
    """Whole calendar months from start date to end date (end - start)."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return months


def detect_a8(links, post_date):
    """A8 (candidate): post links to a domain registered recently,
    under 6 months (2). Fires once per post, on the linked domain's age,
    not the platform's. Returns (fired, note, not_verifiable_domains).

    Each link needs {"domain": ..., "registered": "YYYY-MM-DD" or null}.
    A link with no documented registration date is not_verifiable, not a No.
    """
    not_verifiable = []
    for link in links or []:
        if isinstance(link, str):
            link = {"domain": link, "registered": None}
        d = _normalize_domain(link.get("domain", ""))
        if not d or d in PLATFORM_DOMAINS:
            continue
        registered = link.get("registered")
        if not registered:
            not_verifiable.append(d)
            continue
        try:
            reg = date.fromisoformat(str(registered)[:10])
            posted = date.fromisoformat(str(post_date)[:10])
        except (ValueError, TypeError):
            not_verifiable.append(d)
            continue
        if months_between(reg, posted) < 6:
            return True, "linked domain %s registered %s, %d month(s) before the post (%s)" % (
                d, registered, months_between(reg, posted), post_date), not_verifiable
    return False, "", not_verifiable


def detect_c1(account_age_months):
    """C1: account created recently, under 6 months (2)."""
    if account_age_months is None:
        return False, "not checkable"
    if account_age_months < 6:
        return True, "account age %s month(s), under 6 months" % account_age_months
    return False, ""


def detect_c2(has_profile_photo):
    """C2: no profile photo (1). A stock-image or AI avatar is NOT 'no
    photo' — it is a fabrication sign for B6 instead."""
    if has_profile_photo is None:
        return False, "not checkable"
    if has_profile_photo is False:
        return True, "account has no profile photo"
    return False, ""


def detect_c3(followers, following, generic_name):
    """C3: tiny follower count with a huge following, or generic name (1)."""
    if generic_name:
        return True, "generic name"
    if followers is not None and following is not None:
        if (followers <= C3_TINY_FOLLOWERS and following >= C3_HUGE_FOLLOWING
                and following >= C3_FOLLOWING_RATIO * max(followers, 1)):
            return True, "%s followers with %s following" % (followers, following)
    return False, ""


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

# Manual (judgment) signals: the caller supplies fired + evidence.
# A3: other language/script matching a known state operation.
# A5: verbatim/near-verbatim wording from a documented operation post.
# A6: posting bursts / identical posts / timestamp clustering.
# A7: posted by an identified official state account.
# B1-B6: propaganda techniques.
MANUAL_SIGNALS = ["A3", "A5", "A6", "A7", "B1", "B2", "B3", "B4", "B5", "B6"]

# Plain-language descriptions for the report.
SIGNAL_DESCRIPTIONS = {
    "A1": "Russian language or Cyrillic in the post",
    "A2": "Simplified Chinese in the post",
    "A3": "another language matching a known state operation",
    "A4": "links to state-media or state-linked outlets",
    "A5": "wording is verbatim or near-verbatim from a documented operation post",
    "A6": "posting bursts or timestamps clustering around one country's working hours",
    "A7": "posted by an identified official state account (embassy, state-media outlet, or government official)",
    "A8": "links to a domain registered under 6 months ago",
    "B1": "emotionally loaded framing — fear, outrage, or us-vs-them language",
    "B2": "factual claim with no source, or contradicting verified reporting",
    "B3": "impersonation — mimicking a real news outlet, official, or local community page",
    "B4": "aimed at a specific decision — an election, a vaccine, a protest, a boycott",
    "B5": "stolen, recycled, plagiarized, or synthetic media/content",
    "B6": "fake persona — presents as a real local person, voter, or community member, with signs of fabrication",
    "C1": "account created recently (under 6 months)",
    "C2": "no profile photo",
    "C3": "tiny follower count with a huge following, or generic name",
}


def score_post(post, resolve_dates=False, rdap_lookup=None):
    """Score one post (dict in the input schema). Returns a result dict.

    Automatic from the pasted text: URL extraction (links in the text
    are merged with any supplied links), A1/A2 language, A4 state-media
    links, A7 known-account match, B1 loaded wording (auto-fires when
    two or more distinct loaded words or phrases match; a single match
    is a pre-flag the reader confirms — or overrides with b1_override
    when they disagree with an auto-fire). When resolve_dates is True,
    missing domain registration dates are looked up via RDAP first (see
    enrich_links_with_rdap); a failed lookup stays "not verifiable".
    """
    text = post.get("text", "")
    bio = post.get("bio", "")
    original_language = post.get("original_language", "en")
    post_date = post.get("post_date")
    account = post.get("account", {}) or {}
    manual = post.get("manual", {}) or {}

    # Links: supplied links plus every domain pulled out of the pasted
    # text (deduplicated by normalized domain; supplied entries win,
    # so a caller-supplied registration date is kept).
    links = []
    seen_domains = set()
    for link in post.get("links", []) or []:
        if isinstance(link, str):
            link = {"domain": link, "registered": None}
        else:
            link = dict(link)
        d = _normalize_domain(link.get("domain", ""))
        if d and d not in seen_domains:
            seen_domains.add(d)
            links.append(link)
    extracted_domains = extract_urls(text)
    for d in extracted_domains:
        if d not in seen_domains:
            seen_domains.add(d)
            links.append({"domain": d, "registered": None})

    if resolve_dates:
        links = enrich_links_with_rdap(links, post_date, lookup=rdap_lookup)

    fired = {}          # code -> {"points": n, "reason": str}
    not_checkable = []  # codes whose inputs were missing
    notes = []          # warnings / rule applications
    auto = {            # what the engine checked on its own (for the
                        # "How this was checked" section of the report)
        "extracted_domains": extracted_domains,
        "a7_auto": None,
        "b1_preflag": [],
        "rdap_lookups": resolve_dates,
    }

    def add(code, reason):
        fired[code] = {"points": POINTS[code], "reason": reason}

    # --- Layer A: deterministic detectors ---
    ok, reason = detect_a1(text, bio, original_language)
    if ok:
        add("A1", reason)

    ok, reason = detect_a2(text, bio, original_language)
    if ok:
        add("A2", reason)

    ok, matched = detect_a4(links)
    if ok:
        add("A4", "links to state-media domain(s): %s" % ", ".join(matched))

    a8_fired, a8_reason, a8_unknown = detect_a8(links, post_date)
    if a8_fired:
        add("A8", a8_reason)
    for d in a8_unknown:
        notes.append("A8 not verifiable: no documented registration date for %s" % d)

    # --- Layer A: manual signals ---
    for code in ("A3", "A5", "A6"):
        entry = manual.get(code, {}) or {}
        if entry.get("fired"):
            add(code, entry.get("evidence", "") or SIGNAL_DESCRIPTIONS[code])

    # A7: needs an identified official state account AND a fact distinct
    # from any link. One underlying fact cannot fire both A4 and A7: if
    # the only state connection is that the content is from a state-media
    # outlet (e.g. a Sputnik article shared by an undocumented account),
    # A4 captures it and A7 does not fire.
    #
    # Two ways in: (1) manual — the caller says the account is an
    # identified official account and confirms the fact is distinct;
    # (2) automatic — the account NAME matches a known official account
    # (embassy, or a state-media outlet in KNOWN_STATE_OUTLETS). An
    # embassy match is always distinct from a link. An outlet match is
    # distinct only when no A4 link points to that same outlet — an
    # outlet account linking to its own outlet is one fact, so A7 stays
    # silent and a note says so. A non-match never fires A7.
    a7_entry = manual.get("A7", {}) or {}
    account_type = (account.get("type") or "").lower()
    auto_match = detect_a7_auto(account.get("name"))
    if auto_match:
        auto["a7_auto"] = {
            "type": auto_match[0], "outlet": auto_match[1],
            "evidence": auto_match[2],
        }

    manual_candidate = None
    if a7_entry.get("fired"):
        if account_type not in A7_ACCOUNT_TYPES:
            notes.append("A7 claimed but account type '%s' is not an embassy, "
                         "state-media outlet, or government official — A7 not fired"
                         % (account.get("type") or "unknown"))
        elif not a7_entry.get("distinct_fact"):
            notes.append("A7 claimed but the account fact was not marked distinct "
                         "from any link — A7 not fired (one fact cannot fire both A4 and A7)")
        else:
            manual_candidate = (account_type,
                                a7_entry.get("evidence", "") or SIGNAL_DESCRIPTIONS["A7"])

    auto_candidate = None
    if auto_match:
        auto_candidate = (auto_match[0], auto_match[2])

    candidate = manual_candidate or auto_candidate
    if candidate:
        cand_type, cand_evidence = candidate
        if cand_type == "embassy":
            add("A7", cand_evidence)
        elif cand_type == "state_media_outlet":
            outlet = auto_match[1] if auto_match else None
            if outlet:
                outlet_domains = KNOWN_STATE_OUTLETS[outlet][1]
                if any(_domain_matches(d, od) for d in matched for od in outlet_domains):
                    notes.append("A7 matched account name (%s) but the only "
                                 "state connection is the same outlet as the "
                                 "link (A4) — one fact cannot fire both A4 "
                                 "and A7, so A7 did not fire" % cand_evidence)
                else:
                    add("A7", cand_evidence)
            else:
                add("A7", cand_evidence)
        else:  # government_official
            add("A7", cand_evidence)

    # --- Layer B: B1 loaded framing ---
    # Two or more DISTINCT loaded words/phrases fire B1 on their own —
    # that much loaded wording is the framing, not a stray word. One
    # match alone is only a pre-flag: it fires only if the reader
    # confirms it. A reader who disagrees with an auto-fire can uncheck
    # it on the step-2 page, which sets b1_override on the post and
    # suppresses the auto-fire on the final scoring.
    b1_words = detect_b1_preflag(text)
    auto["b1_preflag"] = b1_words
    b1_auto = len(b1_words) >= 2 and not post.get("b1_override")
    if b1_auto:
        add("B1", "loaded framing — matched words: %s" % ", ".join(b1_words))
    elif b1_words and not manual.get("B1", {}).get("fired"):
        if post.get("b1_override"):
            notes.append("B1 pre-flag: loaded wording found (%s) — the "
                         "reader unchecked it, so B1 did not count"
                         % ", ".join(b1_words))
        else:
            notes.append("B1 pre-flag: loaded wording found (%s) — a "
                         "single match does not count on its own; B1 "
                         "fires only if confirmed" % ", ".join(b1_words))
    for code in ("B1", "B2", "B3", "B4", "B5", "B6"):
        if code == "B1" and "B1" in fired:
            continue  # already fired (auto or manual) — keep that reason
        entry = manual.get(code, {}) or {}
        if entry.get("fired"):
            add(code, entry.get("evidence", "") or SIGNAL_DESCRIPTIONS[code])

    # --- Generic account signals (fold into Layer A, cap 4) ---
    c_fired = {}
    ok, reason = detect_c1(account.get("age_months"))
    if ok:
        c_fired["C1"] = {"points": POINTS["C1"], "reason": reason}
    elif account.get("age_months") is None:
        not_checkable.append("C1")

    ok, reason = detect_c2(account.get("has_profile_photo"))
    if ok:
        c_fired["C2"] = {"points": POINTS["C2"], "reason": reason}
    elif account.get("has_profile_photo") is None:
        not_checkable.append("C2")

    ok, reason = detect_c3(account.get("followers"), account.get("following"),
                           account.get("generic_name", False))
    if ok:
        c_fired["C3"] = {"points": POINTS["C3"], "reason": reason}
    elif account.get("followers") is None and not account.get("generic_name", False):
        not_checkable.append("C3")

    c_total = sum(v["points"] for v in c_fired.values())
    c_contribution = min(c_total, C_CAP)
    if c_total > C_CAP:
        notes.append("C-signals total %d, capped at %d into Layer A" % (c_total, C_CAP))

    # --- Totals ---
    a_total = sum(v["points"] for k, v in fired.items() if k.startswith("A")) + c_contribution
    b_total = sum(v["points"] for k, v in fired.items() if k.startswith("B"))

    # A6 needs posting history: if the caller supplied no history flag and
    # did not fire it, record it as not checkable rather than a clean No.
    if not manual.get("A6", {}).get("fired") and post.get("posting_history_available") is not True:
        if "A6" not in not_checkable:
            not_checkable.append("A6")

    return {
        "fired": fired,
        "c_fired": c_fired,
        "c_contribution": c_contribution,
        "layer_a_total": a_total,
        "layer_a_label": label(a_total),
        "layer_b_total": b_total,
        "layer_b_label": label(b_total),
        "not_checkable": sorted(set(not_checkable)),
        "notes": notes,
        "links": links,
        "auto": auto,
    }


def _truncate_text(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def build_how_checked(post, result, factcheck=None):
    """Plain-language account of how the report was reached.

    Every conclusion on the report traces back to a check listed here:
    what the app looked at, what each check looks for, and what it
    found. Written in ordinary words — no black box. Checks the app
    cannot do from the pasted text alone are named as not checked,
    not silently skipped.
    """
    text = post.get("text", "") or ""
    account = post.get("account", {}) or {}
    manual = post.get("manual", {}) or {}
    auto = result.get("auto", {}) or {}
    links = result.get("links", []) or []
    lines = []
    lines.append("HOW THIS WAS CHECKED")
    source = post.get("text_source") or "typed"
    account_bit = ((" and the account name '%s'" % account.get("name"))
                   if account.get("name") else "")
    if source == "screenshot":
        lines.append("The post text came from the screenshot you uploaded "
                     "(%d characters)%s." % (len(text), account_bit))
    elif source == "both":
        lines.append("You pasted the post text and uploaded a screenshot "
                     "(%d characters in total)%s." % (len(text), account_bit))
    else:
        lines.append("You pasted the post text (%d characters)%s."
                     % (len(text), account_bit))
    if post.get("ocr_text"):
        lines.append("Screenshot: the app read the words out of the "
                     "screenshot you uploaded. It read: \"%s\""
                     % _truncate_text(post["ocr_text"], 300))
    if post.get("ocr_note"):
        lines.append("Screenshot: %s" % post["ocr_note"])
    if post.get("post_url"):
        lines.append("The post link you gave (%s) was kept for reference "
                     "only — the app never opened it." % post["post_url"])
    lines.append("")
    lines.append("What the app looked at, and what each check looks for:")
    lines.append("  - Language: the app reads the text itself for Russian "
                 "(Cyrillic letters) and Chinese characters, and uses the "
                 "language the post was written in. %s"
                 % ("It found: %s." % "; ".join(
                     [result["fired"][c]["reason"] for c in ("A1", "A2")
                      if c in result["fired"]])
                     if any(c in result["fired"] for c in ("A1", "A2"))
                     else "Neither was found in this post."))
    if links:
        lines.append("  - Links: the app pulled %d link(s) out of the text "
                     "(%s) and checked each domain against a list of known "
                     "state-media outlets (RT, Sputnik, Xinhua, CGTN, "
                     "Press TV, TASS, RIA, and equivalents). %s"
                     % (len(links), ", ".join(
                         _normalize_domain(l.get("domain", "")) for l in links),
                         ("It matched: %s." % result["fired"]["A4"]["reason"])
                         if "A4" in result["fired"]
                         else "None of them is on the list."))
    else:
        lines.append("  - Links: no links were found in the pasted text, so "
                     "there was nothing to check against the state-media list.")
    rdap_dates = [l for l in links
                  if l.get("registered") and _normalize_domain(l.get("domain", "")) not in PLATFORM_DOMAINS]
    if rdap_dates:
        lines.append("  - Domain age: the app looked up when each linked "
                     "domain was registered (public RDAP registry data) and "
                     "compared it with the post date. %s"
                     % ("It found: %s." % result["fired"]["A8"]["reason"]
                         if "A8" in result["fired"]
                         else "No linked domain was registered under 6 months "
                              "before the post."))
    elif links:
        lines.append("  - Domain age: the app could not verify when the linked "
                     "domain(s) were registered (no date was supplied and the "
                     "registry lookup did not return one), so this check is "
                     "marked not verifiable — never guessed.")
    a7_auto = auto.get("a7_auto")
    if "A7" in result["fired"]:
        account_line = "It matched: %s." % result["fired"]["A7"]["reason"]
    elif a7_auto:
        account_line = ("The name matched %s, but the post links to the same "
                        "outlet, so that counts once (as a link) and A7 did "
                        "not fire." % a7_auto["evidence"])
    else:
        account_line = ("The name did not match any known official account, "
                        "so nothing was claimed about it.")
    lines.append("  - Account: the app checked the account name against "
                 "known official accounts — embassies, and state-media "
                 "outlets such as RT, Sputnik, Xinhua, CGTN, Press TV, "
                 "TASS, and RIA. %s" % account_line)
    preflag = auto.get("b1_preflag", [])
    if preflag:
        if "B1" in result["fired"]:
            if manual.get("B1", {}).get("fired"):
                lines.append("  - Loaded wording: the app scanned the text "
                             "for a small list of loaded words and found: "
                             "%s. You confirmed the framing is meant to "
                             "provoke rather than inform, so B1 fired."
                             % ", ".join(preflag))
            else:
                lines.append("  - Loaded wording: the app scanned the text "
                             "for a small list of loaded words and found: "
                             "%s. Two or more distinct matches count as "
                             "loaded framing, so B1 fired on its own."
                             % ", ".join(preflag))
        elif post.get("b1_override"):
            lines.append("  - Loaded wording: the app scanned the text "
                         "for a small list of loaded words and found: %s. "
                         "That would have counted, but you unchecked the "
                         "question, so B1 did not fire." % ", ".join(preflag))
        else:
            lines.append("  - Loaded wording: the app scanned the text "
                         "for a small list of loaded words and found: %s. "
                         "Only one distinct match was found, so it does "
                         "not count on its own — B1 fires only if you "
                         "confirm the framing is meant to provoke rather "
                         "than inform." % ", ".join(preflag))
    else:
        lines.append("  - Loaded wording: the app scanned the text for a "
                     "small list of loaded words (such as 'traitor', "
                     "'hoax', 'rigged') and found none of them.")
    confirmed = [c for c in ("B2", "B3", "B6", "B1", "A5")
                 if manual.get(c, {}).get("fired")]
    if confirmed:
        lines.append("  - Your answers: you confirmed %s."
                     % ", ".join("%s (%s)" % (c, SIGNAL_DESCRIPTIONS[c])
                                 for c in confirmed))
    else:
        lines.append("  - Your answers: you confirmed none of the optional "
                     "questions, so only the automatic checks counted.")
    if factcheck is not None:
        claims = factcheck.get("claims") or []
        found = sum(1 for c in claims if c.get("status") == "checked")
        if not claims:
            lines.append("  - Fact-checking: no checkable claims were "
                         "found in the text, so there was nothing to look up.")
        elif factcheck.get("checked_live"):
            lines.append("  - Fact-checking: the app pulled %d checkable "
                         "claim(s) out of the text and looked each one up "
                         "against published fact-checkers (Google Fact "
                         "Check Tools). %d of them had already been "
                         "fact-checked." % (len(claims), found))
        else:
            lines.append("  - Fact-checking: the app pulled %d checkable "
                         "claim(s) out of the text, but no fact-check key "
                         "is set up, so it could not look them up live — "
                         "the report links to the search for each claim "
                         "instead." % len(claims))
    lines.append("")
    lines.append("How the scores are built: every signal that fired adds "
                 "its points (shown beside it above). The two layers are "
                 "scored separately — 0–2 points is Low, 3–5 is Medium, "
                 "6 or more is High. Account signals (new account, no "
                 "photo, tiny followers) fold into the origin score only, "
                 "capped at 4 points. There is no single yes-or-no verdict "
                 "— the scores come from the signals listed above, and you "
                 "judge from there.")
    not_checked = []
    if not manual.get("A5", {}).get("fired"):
        not_checked.append("A5 wording match (needs comparing the text "
                           "against published operation-report wording — "
                           "the app has no corpus to match against)")
    if "A6" in result.get("not_checkable", []):
        not_checked.append("A6 posting bursts (needs the account's posting "
                           "history, not just this one post)")
    not_checked.append("B4 specific decision (needs judging what choice the "
                       "post pushes the reader toward)")
    not_checked.append("B5 stolen or synthetic media (needs a reverse "
                       "image search or checking where the media appeared "
                       "first)")
    if not manual.get("A3", {}).get("fired"):
        not_checked.append("A3 other-language operation match (needs "
                           "comparing the language against published "
                           "operation reports)")
    lines.append("What the app could not check from the pasted text alone: "
                 "%s." % "; ".join(not_checked))
    return "\n".join(lines)


def build_report(post, result, factcheck=None, api_key=None):
    """v4-style report: lead with Layer B, Layer A as supporting context,
    never a flat yes/no. Always lists which signals fired. When no
    fact-check result is passed in, the report runs the fact-check step
    itself (no live lookups without an API key — see check_claims) and
    adds the "What the sources say" section before "How this was
    checked"."""
    lines = []
    lines.append("Trace the Post — provenance report (checklist v4)")
    lines.append("")
    lines.append("PROPAGANDA LIKELIHOOD — %s (%d points)"
                 % (result["layer_b_label"], result["layer_b_total"]))
    b_fired = {k: v for k, v in result["fired"].items() if k.startswith("B")}
    if b_fired:
        lines.append("What this post is doing:")
        for code in sorted(b_fired):
            lines.append("  - %s: %s (%d pts): %s"
                         % (code, SIGNAL_DESCRIPTIONS[code], b_fired[code]["points"],
                            b_fired[code]["reason"] or ""))
    else:
        lines.append("No propaganda technique was found in this post.")
    lines.append("")
    lines.append("LIKELY ORIGIN — %s (%d points) — supporting context"
                 % (result["layer_a_label"], result["layer_a_total"]))
    a_fired = {k: v for k, v in result["fired"].items() if k.startswith("A")}
    if a_fired or result["c_fired"]:
        lines.append("Origin signals that fired:")
        for code in sorted(a_fired):
            lines.append("  - %s: %s (%d pts): %s"
                         % (code, SIGNAL_DESCRIPTIONS[code], a_fired[code]["points"],
                            a_fired[code]["reason"] or ""))
        for code in sorted(result["c_fired"]):
            lines.append("  - %s: %s (%d pts): %s [account signal, folds into origin]"
                         % (code, SIGNAL_DESCRIPTIONS[code], result["c_fired"][code]["points"],
                            result["c_fired"][code]["reason"] or ""))
    else:
        lines.append("No origin signal fired.")
    lines.append("")
    lines.append("Origin is often unprovable from a single post — a Low origin "
                 "score does not mean the post is harmless, and a Medium/High "
                 "origin score does not by itself prove the post is propaganda.")
    if result["layer_b_label"] in ("Medium", "High"):
        lines.append("This post shows manipulation: see the propaganda signals above.")
    elif result["layer_a_label"] in ("Medium", "High"):
        lines.append("The origin looks state-linked, but the post itself shows "
                     "no manipulation technique in the text.")
    if result["not_checkable"]:
        lines.append("")
        lines.append("Not checkable from what was supplied: %s"
                     % ", ".join(result["not_checkable"]))
    if result["notes"]:
        lines.append("")
        for note in result["notes"]:
            lines.append("Note: %s" % note)
    if factcheck is None:
        factcheck = check_claims(post.get("text", ""), api_key=api_key)
    lines.append("")
    lines.append(build_factcheck_section(factcheck))
    lines.append("")
    lines.append(build_how_checked(post, result, factcheck=factcheck))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

EXAMPLE_POST = {
    "text": "Example post text goes here.",
    "original_language": "en",
    "bio": "",
    "links": [{"domain": "example.com", "registered": None}],
    "post_date": "2026-11-30",
    "post_url": "",
    "posting_history_available": False,
    "account": {
        "name": "",
        "type": "ordinary",
        "age_months": None,
        "has_profile_photo": None,
        "followers": None,
        "following": None,
        "generic_name": False,
    },
    "manual": {
        "A3": {"fired": False, "evidence": ""},
        "A5": {"fired": False, "evidence": ""},
        "A6": {"fired": False, "evidence": ""},
        "A7": {"fired": False, "evidence": "", "distinct_fact": False},
        "B1": {"fired": False, "evidence": ""},
        "B2": {"fired": False, "evidence": ""},
        "B3": {"fired": False, "evidence": ""},
        "B4": {"fired": False, "evidence": ""},
        "B5": {"fired": False, "evidence": ""},
        "B6": {"fired": False, "evidence": ""},
    },
}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Trace the Post — v4 scoring engine (test version).")
    parser.add_argument("input", nargs="?",
                        help="JSON file with one post (see --example).")
    parser.add_argument("--example", action="store_true",
                        help="Print the input JSON schema example and exit.")
    parser.add_argument("--json", action="store_true",
                        help="Also print the full result as JSON.")
    parser.add_argument("--rdap", action="store_true",
                        help="Look up missing domain registration dates "
                             "via RDAP before scoring (A8).")
    parser.add_argument("--selftest", action="store_true",
                        help="Run the built-in logic tests and exit.")
    args = parser.parse_args(argv)

    if args.example:
        print(json.dumps(EXAMPLE_POST, indent=2))
        return 0

    if args.selftest:
        import subprocess
        here = __file__.rsplit("/", 1)[0] or "."
        test_file = here + "/test_trace_the_post.py"
        return subprocess.call([sys.executable, "-m", "unittest", "test_trace_the_post", "-v"],
                               cwd=here)

    if not args.input:
        parser.error("give a post JSON file, or use --example / --selftest")

    with open(args.input, encoding="utf-8") as fh:
        post = json.load(fh)
    result = score_post(post, resolve_dates=args.rdap)
    print(build_report(post, result, api_key=factcheck_api_key()))
    if args.json:
        print("")
        print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
