"""
Trace the Post — paste-a-post web app (test version).

Wraps the v4 scoring engine (trace_the_post.py) in a small FastAPI app.

The front door (Dec 6, 2026 rebuild): the user pastes the POST TEXT and
the app does the looking up. No questionnaire up front. (Dec 7, 2026:
a screenshot of the post can be uploaded instead — the app reads the
words out of the picture with OCR and scores those, showing the words
it read so the reader can correct them.)

  GET  /            paste-the-post form (text, account name, optional
                    date / post link / account details)
  POST /analyze     the app scores everything it can on its own —
                    language, links pulled from the text, state-media
                    match, account-name match, domain ages (RDAP) —
                    then shows a short optional quick check
  POST /report      final report, with the user's optional answers
                    folded in (Layer B first, every signal shown,
                    plus "How this was checked")
  POST /api/analyze JSON API — accepts the engine input schema, returns
                    the result dict (see README.md for the schema)
  GET  /health      {"status": "ok", "checklist": "v4"}

Design notes (from the v4 checklist, and from Mandy's Dec 6 direction):
  - Paste text in, answers out. The user never has to go and look
    things up to use the app: the app extracts the links itself, checks
    them against the state-media list, looks up how new the domains are,
    and checks the account name against known official accounts.
  - When the post is a picture, the reader uploads a screenshot and
    the app reads the words out of it (OCR.space free API) and scores
    those words like pasted text. The words it read are shown on the
    next page in an editable box, so misreads can be corrected before
    the report. If the words cannot be read, the app says so plainly
    and falls back to the pasted text — or asks the reader to type the
    text in. Uploaded images are processed in memory only and never
    saved.
  - The post link the user gives is for reference only — the app never
    opens or fetches it.
  - After the automatic scores, at most three quick optional confirms
    (unsourced claim, impersonation, fake persona), plus one loaded-
    wording confirm that only appears when the app spotted loaded words,
    and one advanced wording-match confirm for people who have checked
    the operation reports. All default to no; all are optional — except
    the loaded-wording one, which comes pre-ticked when the app found
    two or more distinct loaded words (that counts as loaded framing
    on its own) and can be unticked to override it.
  - The report leads with Layer B (propaganda likelihood) and presents
    Layer A (origin) as supporting context. Never a flat yes/no. It ends
    with "How this was checked" — a plain-language account of every
    check, so each conclusion is traceable to a check the reader can
    read about right there.
  - Fact-checking (Dec 7, 2026): the report also pulls the checkable
    claims out of the post and looks each one up against published
    fact-checkers (Google Fact Check Tools API, key from the
    FACTCHECK_API_KEY environment variable). Any verdict shown comes
    from the named fact-checker, with a link — the app never calls a
    post true or false on its own. No match means "no fact-check
    found", and without a key the report lists the claims with a
    one-click search link for each one. The check runs on the final
    report text, so it covers words read out of a screenshot too.
  - Nothing here proves origin or intent. The report lists which signals
    fired and lets the reader judge.
"""

import html
import json

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from trace_the_post import (
    build_how_checked,
    build_report,
    check_claims,
    factcheck_api_key,
    ocr_extract_text,
    prepare_image_for_ocr,
    score_post,
)

app = FastAPI(title="Trace the Post (test version)")

# Screenshot uploads: PNG/JPG (and friends) only, max 5 MB. The OCR
# service itself caps files at 1 MB on the free plan — larger images
# are shrunk in memory first (see prepare_image_for_ocr).
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
}

# ---------------------------------------------------------------------------
# Form content
# ---------------------------------------------------------------------------

# Quick-check confirms shown after the automatic scores. All optional,
# all default to no. (code, question, hint)
QUICK_CONFIRMS = [
    ("B2", "Does it make a factual claim with no source, or one that "
           "contradicts verified reporting?",
     "Only tick this if you have checked the claim — name it in your head, "
     "not here; the tick is the answer."),
    ("B3", "Does the account or page pretend to be a real news outlet, "
           "official, or local community page?",
     "Compare the name and handle against the real one. A lookalike is "
     "enough — it does not have to be perfect."),
    ("B6", "Does the account present as a real local person, voter, or "
           "community member — with signs the identity is made up?",
     "Signs: created very recently, stock or AI avatar, empty or "
     "copy-paste history, no real-world footprint."),
]

A5_ADVANCED = (
    "A5",
    "Is the post text word-for-word (or near word-for-word) from a "
    "documented operation post?",
    "Advanced — only tick this if you have checked the text against "
    "published operation-report wording, and only against a source OTHER "
    "than the post's own source. Sharing a phrase or a theme does not count.",
)

ACCOUNT_TYPES = [
    ("", "Not sure — leave blank"),
    ("ordinary", "Ordinary account"),
    ("embassy", "Embassy account"),
    ("state_media_outlet", "State-media outlet account"),
    ("government_official", "Government official account"),
    ("government_agency", "Government agency / service account (e.g. weather service)"),
    ("fake_outlet", "Fake outlet (impersonating a real one)"),
    ("fake_persona", "Account presenting as a real person"),
]

ACCOUNT_TYPE_LABELS = dict(ACCOUNT_TYPES)

PAGE_CSS = """
body { font-family: system-ui, -apple-system, sans-serif; max-width: 720px;
       margin: 2rem auto; padding: 0 1rem; line-height: 1.5;
       color: #1a1a1a; background: #fff; }
h1 { font-size: 1.6rem; margin-bottom: 0.2rem; }
h2 { font-size: 1.2rem; margin-top: 1.75rem; }
p.sub { color: #555; margin-top: 0; }
label { display: block; font-weight: 600; margin: 1rem 0 0.25rem; }
input[type=text], input[type=date], input[type=number], select, textarea {
  width: 100%; padding: 0.5rem; border: 1px solid #999; border-radius: 4px;
  font: inherit; box-sizing: border-box; }
textarea { min-height: 140px; }
.hint { font-size: 0.85rem; color: #555; font-weight: 400; margin: 0.15rem 0 0; }
.q { border: 1px solid #ccc; border-radius: 6px; padding: 0.75rem 1rem;
     margin: 0.75rem 0; }
.q label { margin: 0; font-weight: 600; }
.q .hint { margin-top: 0.25rem; }
.q input[type=text] { margin-top: 0.5rem; }
button { margin-top: 1.5rem; padding: 0.75rem 1.5rem; font: inherit;
         font-weight: 600; background: #1a1a1a; color: #fff; border: none;
         border-radius: 6px; cursor: pointer; }
button:hover { background: #333; }
pre.report { white-space: pre-wrap; background: #f6f6f6; border: 1px solid #ddd;
             border-radius: 6px; padding: 1rem; font-size: 0.95rem; }
a { color: #1a5fb4; }
.small { font-size: 0.85rem; color: #555; }
.optional { border: 1px dashed #999; border-radius: 6px; padding: 0.25rem 1rem 1rem;
            margin-top: 1rem; }
.optional h2 { margin-top: 0.75rem; }
.check { background: #f6f6f6; border: 1px solid #ddd; border-radius: 6px;
         padding: 1rem; margin: 1rem 0; }
.check ul { margin: 0.5rem 0; }
.error { color: #a00; font-weight: 600; }
"""


def _confirm_block(code, question, hint, checked=False):
    return (
        '<div class="q">'
        '<label><input type="checkbox" name="c_%s" value="yes"%s> %s</label>'
        '<p class="hint">%s</p>'
        "</div>" % (code, " checked" if checked else "",
                    html.escape(question), html.escape(hint))
    )


def form_page(error="", text="", account_name=""):
    account_opts = "\n".join(
        '<option value="%s">%s</option>' % (v, n) for v, n in ACCOUNT_TYPES)
    err = ('<p class="error">%s</p>' % html.escape(error)) if error else ""
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trace the Post — test version</title>
<style>%s</style></head><body>
<h1>Trace the Post</h1>
<p class="sub"><strong>Paste a post, see where it came from and what it's trying to do.</strong></p>
<p>Trace the Post scores a social media post against a published checklist of signals from documented influence operations: the language it uses, the outlets it links to, whether its wording matches a known operation, how new its account and linked domains are, and the manipulation techniques inside it — loaded framing, unsourced claims, impersonation, fake personas. It also pulls the checkable claims out of the post and looks each one up against published fact-checkers, so you can see what the sources say about whether the content is true. Any verdict shown comes from the fact-checker, with a link — never from the app. You get two clear scores, origin and manipulation, with every signal that fired listed right beside them. No black box, no flat verdict: the evidence is there for you to judge.</p>
<h2>How it checks a post</h2>
<p>You paste the post text — that's it. The app reads what language it's in, pulls every link out of the text and checks the domains against a list of known state-media outlets, looks up how recently those domains were registered, and checks the account name against known official accounts — embassies and state-media outlets. It also scans for loaded wording — two or more loaded words count as loaded framing — and it pulls out the most checkable claims — numbers, dates, quotes, who-said-what — and looks each one up against published fact-checkers. When the post is a picture — a screenshot, a meme, a photo with words on it — upload the screenshot instead and the app reads the words out of it and scores those. What it can't work out on its own, it asks you — at most three quick questions, all optional. Every score comes from the signals that fired, and the report shows each one and how it was checked.</p>
<h2>Check a post</h2>
%s
<form method="post" action="/analyze" enctype="multipart/form-data">
<label for="text">Post text</label>
<textarea id="text" name="text"
 placeholder="Paste the post text here — the whole post, links and all.">%s</textarea>
<p class="hint">The app pulls the links out of the text itself. You do not
have to list them. Or upload a screenshot below instead — the app
reads the words out of the picture.</p>

<label for="screenshot">Screenshot of the post — optional</label>
<input type="file" id="screenshot" name="screenshot"
 accept="image/png,image/jpeg,image/gif,image/webp,image/bmp">
<p class="hint">Use this when the post is a picture. The app reads the
words out of the screenshot and scores those, and shows you the words
it read so you can correct them. Max 5 MB. The image is only used to
read the text — it is not saved anywhere.</p>

<label for="account_name">Account name or handle</label>
<input type="text" id="account_name" name="account_name" value="%s"
 placeholder="e.g. Russian Embassy in London (optional)">
<p class="hint">The name as it appears on the post. The app checks it
against known official accounts — embassies and state-media outlets —
so you don't have to work out what it is yourself.</p>

<label for="post_date">Post date</label>
<input type="date" id="post_date" name="post_date">
<p class="hint">Optional — needed for the domain-age check. Leave blank if
unknown.</p>

<label for="post_url">Link to the post</label>
<input type="text" id="post_url" name="post_url"
 placeholder="https://… (optional, for reference only)">
<p class="hint">Kept for reference only. The app never opens it.</p>

<div class="optional">
<h2>About the account — optional</h2>
<p class="hint">Only fill in what you can see on the profile. Leave the
rest blank — the app says "not checkable", never guesses.</p>

<label for="age_months">Account age (months)</label>
<input type="number" id="age_months" name="age_months" min="0" placeholder="Leave blank if unknown">

<label for="has_photo">Profile photo?</label>
<select id="has_photo" name="has_photo">
<option value="">Unknown</option>
<option value="yes">Yes, it has one</option>
<option value="no">No profile photo</option>
</select>
<p class="hint">A stock-image or AI avatar counts as "yes" — it is a
fabrication sign, not a missing photo.</p>

<label for="followers">Followers</label>
<input type="number" id="followers" name="followers" min="0" placeholder="Leave blank if unknown">
<label for="following">Following</label>
<input type="number" id="following" name="following" min="0" placeholder="Leave blank if unknown">
<label><input type="checkbox" name="generic_name" value="yes">
The account name is generic (e.g. a random-words handle)</label>

<label for="account_type">Account type — only if you know it</label>
<select id="account_type" name="account_type">%s</select>
<p class="hint">Only pick one if you are sure. An embassy, state-media
outlet, or government official account is an origin signal — but only
when it is a different fact from any link in the post.</p>
</div>

<button type="submit">Check this post</button>
</form>
<h2>About Trace the Post</h2>
<p>Every day, posts try to shape what you believe — and it's hard to tell which ones are real. Trace the Post helps you check.</p>
<p>Paste a post, and it scores it against a published checklist of signals from documented influence operations: the language it uses, the outlets it links to, whether its wording matches a known operation, how new its account and linked domains are — and the techniques inside it, from loaded framing and unsourced claims to impersonation and fake personas.</p>
<p>Some things it checks on its own. The judgment calls, the ones that need a human eye, it asks you as plain questions, so you see the reasoning instead of getting a black-box verdict. Then you get your report: two clear scores, one for origin and one for manipulation, with every signal that fired listed right beside them.</p>
<p>No flat yes or no. No hidden verdict. Just the evidence, so you can judge for yourself.</p>
<p class="small">Test version, Dec 7, 2026. Unvalidated against the 40
hand-scored posts — see README.md. The domain-age signal is a candidate.
Screenshots are read with the OCR.space free API; uploaded images are
sent there only to read the text and are not stored by the app.
Fact-checking looks claims up against published fact-checkers; live
lookups need a free Google Fact Check Tools key (see README.md) — without
one, the report lists the claims with a link to check each one yourself.</p>
</body></html>""" % (PAGE_CSS, err, html.escape(text),
                     html.escape(account_name, quote=True), account_opts)


def _auto_summary_html(post, result):
    """Compact summary of what the app found on its own (step 2 page)."""
    fired = result["fired"]
    auto_codes = [c for c in sorted(fired)
                  if c.startswith(("A", "C"))]
    lines = ['<div class="check">',
             "<h2>What the app found on its own</h2>"]
    if auto_codes:
        lines.append("<ul>")
        for code in auto_codes:
            lines.append("<li><strong>%s</strong> (%d pts): %s</li>"
                         % (html.escape(code), fired[code]["points"],
                            html.escape(fired[code]["reason"] or "")))
        lines.append("</ul>")
    else:
        lines.append("<p>Nothing fired automatically — no language signal, "
                     "no state-media link, no known official account, no "
                     "recently registered domain.</p>")
    lines.append("<p>So far: origin <strong>%s</strong> (%d points), "
                 "propaganda <strong>%s</strong> (%d points). The questions "
                 "below can only add to this — they are all optional.</p>"
                 % (result["layer_a_label"], result["layer_a_total"],
                    result["layer_b_label"], result["layer_b_total"]))
    preflag = result.get("auto", {}).get("b1_preflag", [])
    if preflag:
        if "B1" in result.get("fired", {}):
            lines.append("<p>The app spotted loaded wording in the text: "
                         "<strong>%s</strong>. Two or more distinct "
                         "matches count as loaded framing, so B1 is already "
                         "counted — the question below is ticked, and you "
                         "can untick it if you disagree.</p>"
                         % html.escape(", ".join(preflag)))
        else:
            lines.append("<p>The app spotted loaded wording in the text: "
                         "<strong>%s</strong>. One match alone does not "
                         "count — the question below asks you to confirm "
                         "it.</p>" % html.escape(", ".join(preflag)))
    for note in result.get("notes", []):
        lines.append("<p class=\"small\">Note: %s</p>" % html.escape(note))
    lines.append("</div>")
    return "\n".join(lines)


def check_page(post, result, links, ocr_text="", ocr_error=None):
    """Step 2: automatic scores + the optional quick check.

    When the scored text came from a screenshot, `ocr_text` is the text
    the app read out of it, shown here in an editable box so the reader
    can correct anything misread before the report is built. When the
    screenshot could not be read, `ocr_error` says so plainly.
    """
    summary = _auto_summary_html(post, result)
    confirms = "\n".join(_confirm_block(c, q, h) for c, q, h in QUICK_CONFIRMS)
    ocr_block = ""
    if ocr_error:
        ocr_block = (
            '<div class="check"><p class="error">The app could not read '
            'the words out of your screenshot: %s</p>'
            '<p>Only the text you pasted was scored. If you want the '
            "picture's words scored, type them into the post text box "
            "and start over — or try a clearer screenshot.</p></div>"
            % html.escape(ocr_error))
    elif ocr_text:
        ocr_block = (
            '<h2>Words read from your screenshot</h2>'
            '<p class="hint">Check this — the app reads pictures, not '
            'minds. Correct anything it misread before you finish the '
            'report. This text is scored together with the text you '
            'pasted.</p>'
            '<textarea name="ocr_text">%s</textarea>' % html.escape(ocr_text))
    b1_block = ""
    preflag = result.get("auto", {}).get("b1_preflag", [])
    b1_auto = "B1" in result.get("fired", {})
    if preflag:
        if b1_auto:
            b1_block = _confirm_block(
                "B1",
                "Does the post use fear, outrage, or us-vs-them language to "
                "provoke a reaction rather than inform?",
                "The app found these loaded words in the text: %s. Two or "
                "more distinct matches count as loaded framing, so this is "
                "already ticked — untick it if you think the framing is "
                "not loaded."
                % ", ".join(preflag),
                checked=True)
            # Tells the report step the box was pre-ticked by an auto-fire,
            # so an untick is an override, not a shrug.
            b1_block += '<input type="hidden" name="b1_auto" value="yes">'
        else:
            b1_block = _confirm_block(
                "B1",
                "Does the post use fear, outrage, or us-vs-them language to "
                "provoke a reaction rather than inform?",
                "The app found these loaded words in the text: %s. Only tick "
                "this if the framing is meant to provoke rather than inform — "
                "a formal accusation without loaded wording does not count."
                % ", ".join(preflag))
    a5_block = _confirm_block(*A5_ADVANCED)
    account = post.get("account", {}) or {}
    hidden = """
<input type="hidden" name="text" value="%s">
<input type="hidden" name="account_name" value="%s">
<input type="hidden" name="account_type" value="%s">
<input type="hidden" name="post_date" value="%s">
<input type="hidden" name="post_url" value="%s">
<input type="hidden" name="age_months" value="%s">
<input type="hidden" name="has_photo" value="%s">
<input type="hidden" name="followers" value="%s">
<input type="hidden" name="following" value="%s">
<input type="hidden" name="generic_name" value="%s">
<input type="hidden" name="links_json" value='%s'>
<input type="hidden" name="text_source" value="%s">
<input type="hidden" name="ocr_note" value="%s">
""" % (
        html.escape(post.get("pasted_text", post.get("text", "")), quote=True),
        html.escape(account.get("name", ""), quote=True),
        html.escape(account.get("type", ""), quote=True),
        html.escape(post.get("post_date") or "", quote=True),
        html.escape(post.get("post_url") or "", quote=True),
        html.escape(str(account.get("age_months") if account.get("age_months") is not None else ""), quote=True),
        html.escape({"True": "yes", "False": "no"}.get(
            str(account.get("has_profile_photo")), ""), quote=True),
        html.escape(str(account.get("followers") if account.get("followers") is not None else ""), quote=True),
        html.escape(str(account.get("following") if account.get("following") is not None else ""), quote=True),
        "yes" if account.get("generic_name") else "",
        html.escape(json.dumps(links), quote=True),
        html.escape(post.get("text_source") or "typed", quote=True),
        html.escape(post.get("ocr_note") or "", quote=True),
    )
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trace the Post — quick check</title>
<style>%s</style></head><body>
<h1>Trace the Post — quick check</h1>
<p>The app has done what it can on its own. These questions are optional —
answer only what you know, or skip them all and finish the report.</p>
%s
<form method="post" action="/report">
%s
<h2>Quick check (optional)</h2>
%s
%s
<h2>Advanced (optional)</h2>
%s
<p class="hint">Only for the wording-match check, you can say which
operation report you checked against (optional):</p>
<input type="text" name="e_A5" placeholder="e.g. EUvsDisinfo report, March 2026">
%s
<button type="submit">Finish my report</button>
</form>
<p><a href="/">← Start over with another post</a></p>
</body></html>""" % (PAGE_CSS, summary, ocr_block, confirms, b1_block, a5_block, hidden)


def report_page(report_text):
    escaped = html.escape(report_text).replace("\n", "<br>")
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trace the Post — report</title>
<style>%s</style></head><body>
<h1>Trace the Post — report</h1>
<pre class="report">%s</pre>
<p><a href="/">← Score another post</a></p>
</body></html>""" % (PAGE_CSS, escaped)


# ---------------------------------------------------------------------------
# Form -> engine input
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    return form_page()


def _opt_int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _account_from_form(form):
    """Account dict from either step's form fields."""
    has_photo = form.get("has_photo") or ""
    return {
        "name": (form.get("account_name") or "").strip(),
        "type": form.get("account_type") or "ordinary",
        "age_months": _opt_int(form.get("age_months")),
        "has_profile_photo": {"yes": True, "no": False}.get(has_photo),
        "followers": _opt_int(form.get("followers")),
        "following": _opt_int(form.get("following")),
        "generic_name": form.get("generic_name") == "yes",
    }


def _empty_manual():
    return {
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
    }


def _step1_post(form):
    """Step 1: paste the post. Automatic scoring only — no judgment
    questions on this path at all."""
    text = form.get("text") or ""
    return {
        "text": text,
        "pasted_text": text,
        "ocr_text": "",
        "ocr_note": "",
        "text_source": "typed",
        "original_language": "en",
        "bio": "",
        "links": [],
        "post_date": (form.get("post_date") or None),
        "post_url": (form.get("post_url") or "").strip() or None,
        "posting_history_available": False,
        "account": _account_from_form(form),
        "manual": _empty_manual(),
    }


def _manual_from_confirms(form, account):
    """Step 2 confirms -> manual signals. Everything defaults to no.

    A7 comes from the account-type select in the optional account group:
    if the user said the account is an embassy, state-media outlet, or
    government official, that is the manual A7 claim. The engine still
    applies the one-fact rule (an outlet account linking to its own
    outlet does not fire A7) and the account-name auto-match.
    """
    manual = _empty_manual()
    for code in ("B1", "B2", "B3", "B6"):
        if form.get("c_%s" % code) == "yes":
            manual[code]["fired"] = True
            manual[code]["evidence"] = "confirmed by the reader"
    if form.get("c_A5") == "yes":
        manual["A5"]["fired"] = True
        manual["A5"]["evidence"] = (
            (form.get("e_A5") or "").strip()
            or "confirmed against published operation-report wording")
    account_type = (account.get("type") or "").lower()
    if account_type in ("embassy", "state_media_outlet", "government_official"):
        manual["A7"]["fired"] = True
        manual["A7"]["evidence"] = "Account type given as: %s" % ACCOUNT_TYPE_LABELS.get(
            account.get("type") or "", account.get("type") or "")
        # Distinct from any link: an embassy is never the same fact as a
        # link. An outlet is distinct unless the account name matches the
        # same outlet as a link — the engine checks that itself.
        manual["A7"]["distinct_fact"] = True
    return manual


def _final_post(form):
    """Step 2: rebuild the post from the hidden fields, plus the user's
    optional confirms. The OCR text comes back from the editable box on
    the step-2 page, so corrections the reader made are what gets
    scored."""
    try:
        links = json.loads(form.get("links_json") or "[]")
        if not isinstance(links, list):
            links = []
    except (ValueError, TypeError):
        links = []
    account = _account_from_form(form)
    pasted = form.get("text") or ""
    ocr_text = (form.get("ocr_text") or "").strip()
    parts = [p for p in (pasted.strip(), ocr_text) if p]
    post = {
        "text": "\n".join(parts),
        "pasted_text": pasted,
        "ocr_text": ocr_text,
        "ocr_note": (form.get("ocr_note") or "").strip(),
        "text_source": (form.get("text_source") or "typed"),
        "original_language": "en",
        "bio": "",
        "links": links,
        "post_date": (form.get("post_date") or None),
        "post_url": (form.get("post_url") or "").strip() or None,
        "posting_history_available": False,
        "account": account,
        "manual": _manual_from_confirms(form, account),
    }
    # B1 override: the step-2 page pre-ticks the loaded-wording box when
    # the app auto-fired B1 (two or more distinct loaded words). If the
    # reader unticked it, that is a deliberate override — the engine
    # must not auto-fire B1 again on the final scoring.
    if form.get("b1_auto") == "yes" and form.get("c_B1") != "yes":
        post["b1_override"] = True
    return post


def _sniff_image_type(data):
    """Image format from magic bytes, or None if not a known image."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:2] == b"BM":
        return "bmp"
    return None


def process_screenshot(data, content_type, filename, ocr_fn=None):
    """Validate and OCR one uploaded screenshot.

    Returns {"ocr_text": str, "error": str|None, "kind": str|None}.
    `error` is a plain-language reason nothing could be read; `kind`
    is "validation" (the file itself was rejected — not an image, or
    over 5 MB) or "ocr" (the file was fine but the words could not be
    read). `ocr_fn` is injectable for tests; defaults to the live
    OCR.space call. The image is processed in memory only and never
    saved to disk.
    """
    if not data:
        return {"ocr_text": "", "error": "No image was uploaded.",
                "kind": "validation"}
    if len(data) > MAX_UPLOAD_BYTES:
        return {"ocr_text": "",
                "error": "That image is over 5 MB — the app only takes "
                         "screenshots up to 5 MB. Try a smaller or cropped "
                         "screenshot.",
                "kind": "validation"}
    if ((content_type or "") not in ALLOWED_IMAGE_TYPES
            and _sniff_image_type(data) is None):
        return {"ocr_text": "",
                "error": "That file is not an image (PNG or JPG). Upload a "
                         "screenshot of the post instead.",
                "kind": "validation"}
    if _sniff_image_type(data) is None:
        return {"ocr_text": "",
                "error": "That file could not be read as an image. Upload a "
                         "PNG or JPG screenshot of the post instead.",
                "kind": "validation"}
    try:
        prepared, prepared_name, _note = prepare_image_for_ocr(
            data, filename or "screenshot.png")
    except ValueError as exc:
        return {"ocr_text": "", "error": str(exc) + ". Upload a smaller "
                "screenshot, or type the post text in yourself.",
                "kind": "validation"}
    extract = ocr_fn or ocr_extract_text
    text, error = extract(prepared, prepared_name)
    if error:
        return {"ocr_text": "", "error": error, "kind": "ocr"}
    return {"ocr_text": text, "error": None, "kind": None}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/analyze", response_class=HTMLResponse)
async def analyze(request: Request):
    form = await request.form()
    pasted = (form.get("text") or "")
    account_name = (form.get("account_name") or "").strip()
    post = _step1_post(form)
    ocr_text, ocr_error, ocr_note = "", None, ""
    text_source = "typed"
    upload = form.get("screenshot")
    if upload is not None and getattr(upload, "filename", ""):
        data = await upload.read()
        shot = process_screenshot(data, upload.content_type, upload.filename)
        if shot["error"] and shot["kind"] == "validation":
            # Bad file — reject it and send the reader back to the form,
            # with what they typed kept in place.
            return form_page(error=shot["error"], text=pasted,
                             account_name=account_name)
        if shot["error"]:
            # The file was fine but the words could not be read. Fall
            # back to the pasted text if there is any; otherwise send
            # the reader back to type the text in.
            ocr_error = shot["error"]
            if not pasted.strip():
                return form_page(
                    error=ocr_error + " Type the words from the post in "
                    "yourself — that is all the app needs to start.",
                    text=pasted, account_name=account_name)
            ocr_note = ocr_error + " Only the text you pasted was scored."
        else:
            ocr_text = shot["ocr_text"]
            text_source = "both" if pasted.strip() else "screenshot"
    parts = [p for p in (pasted.strip(), ocr_text.strip()) if p]
    post["text"] = "\n".join(parts)
    post["ocr_text"] = ocr_text
    post["ocr_note"] = ocr_note
    post["text_source"] = text_source
    if not post["text"].strip():
        return form_page(
            error="Paste the post text first — or upload a screenshot of "
                  "the post. That is all the app needs to start.",
            text=pasted, account_name=account_name)
    # Automatic checks, including live domain-age lookups for the links
    # the app pulled out of the text.
    result = score_post(post, resolve_dates=True)
    return check_page(post, result, result["links"],
                      ocr_text=ocr_text, ocr_error=ocr_error)


@app.post("/report", response_class=HTMLResponse)
async def report(request: Request):
    form = await request.form()
    post = _final_post(form)
    if not post["text"].strip():
        return form_page(
            error="Paste the post text first — or upload a screenshot of "
                  "the post. That is all the app needs to start.")
    # Links already carry their registration dates from step 1; no
    # second RDAP round. The fact-check step runs here, on the final
    # text — including any OCR text the reader corrected on step 2.
    result = score_post(post)
    factcheck = check_claims(post["text"], api_key=factcheck_api_key())
    return report_page(build_report(post, result, factcheck=factcheck))


@app.post("/api/analyze")
async def api_analyze(request: Request):
    """JSON API: body is the engine input schema (see README.md). The
    engine extracts links from the text and matches the account name on
    its own; pass "resolve_dates": true to look domain ages up via RDAP.
    """
    post = await request.json()
    result = score_post(post, resolve_dates=bool(post.get("resolve_dates")))
    factcheck = check_claims(post.get("text", ""),
                             api_key=factcheck_api_key())
    return JSONResponse({
        "layer_a_total": result["layer_a_total"],
        "layer_a_label": result["layer_a_label"],
        "layer_b_total": result["layer_b_total"],
        "layer_b_label": result["layer_b_label"],
        "fired": result["fired"],
        "c_fired": result["c_fired"],
        "c_contribution": result["c_contribution"],
        "not_checkable": result["not_checkable"],
        "notes": result["notes"],
        "links": result["links"],
        "auto": result["auto"],
        "factcheck": factcheck,
        "report": build_report(post, result, factcheck=factcheck),
        "how_checked": build_how_checked(post, result, factcheck=factcheck),
    })


@app.get("/health")
def health():
    return {"status": "ok", "checklist": "v4"}
