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

What the engine does NOT do (by design, per the v4 notes):
  - It does not prove origin or intent. Nothing here proves anything; the
    report lists which signals fired and lets the reader judge.
  - It does not look up IP addresses (platforms don't expose them).
  - It does not scrape. In the real tool it works on links the user pastes
    in, plus values the user confirms.
  - A5 (verbatim wording match) is a manual input: the caller must have
    compared the text against published operation-report wording and applies
    the hand-test held-out rule (a match counts only against a source other
    than the post's own source). Sharing a phrase, slogan, or narrative
    theme does NOT fire A5.
  - B1-B6 are manual inputs: they need reading the post and, for B2/B5,
    checking claims and media against outside sources.

Input schema (JSON) — see README.md and the --example flag.
Output: fired signals with points and reasons, Layer A / Layer B totals
and labels, C contribution, not-checkable notes, and the v4-style report
text (Layer B first, Layer A as supporting context, never a flat yes/no).

Status: test version, Nov 30, 2026. UNVALIDATED against the 40 hand-scored
posts — the test dataset build was stopped Nov 30, 2026, so the engine has
only logic tests (see test_trace_the_post.py), not a validation run.
Known limits carried over from v4: A8 is a candidate (one documented fire);
A4's state-media list is conservative (InfoBRICS / operation-run fake
outlets are NOT on it — that ambiguity is unresolved); C3's ratio
thresholds are engine defaults, not checklist wording.
"""

import argparse
import json
import re
import sys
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


def score_post(post):
    """Score one post (dict in the input schema). Returns a result dict."""
    text = post.get("text", "")
    bio = post.get("bio", "")
    original_language = post.get("original_language", "en")
    links = post.get("links", [])
    post_date = post.get("post_date")
    account = post.get("account", {}) or {}
    manual = post.get("manual", {}) or {}

    fired = {}          # code -> {"points": n, "reason": str}
    not_checkable = []  # codes whose inputs were missing
    notes = []          # warnings / rule applications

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
    a7_entry = manual.get("A7", {}) or {}
    account_type = (account.get("type") or "").lower()
    if a7_entry.get("fired"):
        if account_type not in A7_ACCOUNT_TYPES:
            notes.append("A7 claimed but account type '%s' is not an embassy, "
                         "state-media outlet, or government official — A7 not fired"
                         % (account.get("type") or "unknown"))
        elif not a7_entry.get("distinct_fact"):
            notes.append("A7 claimed but the account fact was not marked distinct "
                         "from any link — A7 not fired (one fact cannot fire both A4 and A7)")
        else:
            add("A7", a7_entry.get("evidence", "") or SIGNAL_DESCRIPTIONS["A7"])

    # --- Layer B: manual signals ---
    for code in ("B1", "B2", "B3", "B4", "B5", "B6"):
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
    }


def build_report(post, result):
    """v4-style report: lead with Layer B, Layer A as supporting context,
    never a flat yes/no. Always lists which signals fired."""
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
    "posting_history_available": False,
    "account": {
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
    result = score_post(post)
    print(build_report(post, result))
    if args.json:
        print("")
        print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
