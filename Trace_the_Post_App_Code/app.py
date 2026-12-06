"""
Trace the Post — paste-a-link web app (test version).

Wraps the v4 scoring engine (trace_the_post.py) in a small FastAPI app:

  GET  /            paste-a-post form
  POST /analyze     score the post, show the v4 report (Layer B first)
  POST /api/analyze JSON API — accepts the engine input schema, returns
                     the result dict (see README.md for the schema)

Run it:
  cd test-version
  .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
  then open http://127.0.0.1:8000

Design notes (from the v4 checklist):
  - The app does the checks a program can do on its own: language/script,
    state-media links, domain age (from a registration date the user
    supplies — no WHOIS on this machine, and the app never guesses a date),
    account age/photo/followers.
  - The judgment calls are plain-language questions with yes/no answers
    and a space for the evidence. The app never guesses them.
  - The report leads with Layer B (propaganda likelihood) and presents
    Layer A (origin) as supporting context. Never a flat yes/no.
  - Nothing here proves origin or intent. The report lists which signals
    fired and lets the reader judge.
"""

import html

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse

from trace_the_post import build_report, score_post

app = FastAPI(title="Trace the Post (test version)")

# ---------------------------------------------------------------------------
# Form page
# ---------------------------------------------------------------------------

# Judgment questions in plain language: (code, question, hint)
QUESTIONS = [
    ("A3", "Is the post in a language other than English, Russian, or Chinese "
           "that matches a known state operation?",
     "Name the language and the operation it matches."),
    ("A5", "Is the post text word-for-word (or near word-for-word) from a "
           "documented operation post?",
     "Check against published operation-report wording — and only against a "
     "source OTHER than the post's own source. Sharing a phrase or a theme "
     "does not count."),
    ("A6", "Did the account post the same thing in a burst, or do its "
           "timestamps cluster around one country's working hours?",
     "Needs the account's posting history, not just this one post."),
    ("A7", "Was this posted by an identified official state account — an "
           "embassy, a state-media outlet, or a government official — "
           "posting as themselves?",
     "Only if that is a DIFFERENT fact from any link in the post. If the "
     "only state connection is a link to state media, that is A4, not A7."),
    ("B1", "Does the post use fear, outrage, or us-vs-them language to "
           "provoke a reaction rather than inform?",
     "Loaded words, all-caps outrage, enemy framing. A formal diplomatic "
     "accusation without loaded wording does not count."),
    ("B2", "Does it make a factual claim with no source, or one that "
           "contradicts verified reporting?",
     "Name the claim and what contradicts it."),
    ("B3", "Does the account or page mimic a real news outlet, official, "
           "or local community page?",
     "Compare the name, logo, and handle against the real one."),
    ("B4", "Is it pushing the reader toward a specific decision — an "
           "election, a vaccine, a protest, a boycott?",
     "Name the decision."),
    ("B5", "Is any photo, video, text, or profile image stolen, recycled, "
           "plagiarized, or AI-generated — presented here as original or real?",
     "Say what it is and where it appeared first, or how you checked."),
    ("B6", "Does the account present as a real local person, voter, or "
           "community member — with signs the identity is made up?",
     "Signs: created very recently, stock or AI avatar, empty or "
     "copy-paste history, no real-world footprint. Needs at least one "
     "sign beyond the persona claim itself."),
]

ACCOUNT_TYPES = [
    ("ordinary", "Ordinary account"),
    ("embassy", "Embassy account"),
    ("state_media_outlet", "State-media outlet account"),
    ("government_official", "Government official account"),
    ("government_agency", "Government agency / service account (e.g. weather service)"),
    ("fake_outlet", "Fake outlet (impersonating a real one)"),
    ("fake_persona", "Account presenting as a real person"),
]

LANGUAGES = [
    ("en", "English"),
    ("ru", "Russian"),
    ("zh", "Chinese"),
    ("fa", "Farsi / Persian"),
    ("other", "Other"),
]

PAGE_CSS = """
body { font-family: system-ui, -apple-system, sans-serif; max-width: 720px;
       margin: 2rem auto; padding: 0 1rem; line-height: 1.5;
       color: #1a1a1a; background: #fff; }
h1 { font-size: 1.6rem; margin-bottom: 0.2rem; }
p.sub { color: #555; margin-top: 0; }
label { display: block; font-weight: 600; margin: 1rem 0 0.25rem; }
input[type=text], input[type=date], input[type=number], select, textarea {
  width: 100%; padding: 0.5rem; border: 1px solid #999; border-radius: 4px;
  font: inherit; box-sizing: border-box; }
textarea { min-height: 120px; }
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
.linkrow { display: flex; gap: 0.5rem; margin-top: 0.5rem; }
.linkrow input[type=text] { flex: 2; }
.linkrow input[type=date] { flex: 1; }
"""


def _question_block(code, question, hint):
    return (
        '<div class="q">'
        '<label><input type="checkbox" name="m_%s" value="yes"> %s</label>'
        '<p class="hint">%s</p>'
        '<input type="text" name="e_%s" placeholder="Evidence — why yes? (optional)">'
        "</div>" % (code, html.escape(question), html.escape(hint), code)
    )


def form_page():
    questions = "\n".join(_question_block(c, q, h) for c, q, h in QUESTIONS)
    account_opts = "\n".join(
        '<option value="%s">%s</option>' % (v, n) for v, n in ACCOUNT_TYPES)
    lang_opts = "\n".join(
        '<option value="%s">%s</option>' % (v, n) for v, n in LANGUAGES)
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trace the Post — test version</title>
<style>%s</style></head><body>
<h1>Trace the Post</h1>
<p class="sub"><strong>Paste a post, see where it came from and what it's trying to do.</strong></p>
<p>Trace the Post scores a social media post against a published checklist of signals from documented influence operations: the language it uses, the outlets it links to, whether its wording matches a known operation, how new its account and linked domains are, and the manipulation techniques inside it — loaded framing, unsourced claims, impersonation, fake personas. You get two clear scores, origin and manipulation, with every signal that fired listed right beside them. No black box, no flat verdict: the evidence is there for you to judge.</p>
<h2>How it works</h2>
<ol>
<li>Paste the link to a post.</li>
<li>Answer a few plain questions about what you see.</li>
<li>Read your report — two scores, every signal shown.</li>
</ol>
<form method="post" action="/analyze">
<label for="text">Post text</label>
<textarea id="text" name="text" required
 placeholder="Paste the post text here."></textarea>

<label for="original_language">Original language</label>
<select id="original_language" name="original_language">%s</select>
<p class="hint">The language the post was written in — a translation has no
Cyrillic or Chinese characters left in it, so this matters.</p>

<label for="post_date">Post date</label>
<input type="date" id="post_date" name="post_date">
<p class="hint">Needed for the domain-age check. Leave blank if unknown.</p>

<label>Links in the post</label>
<div class="linkrow">
<input type="text" name="link_domain_0" placeholder="Domain, e.g. sputnik.by">
<input type="date" name="link_registered_0" title="Domain registration date, if known">
</div>
<div class="linkrow">
<input type="text" name="link_domain_1" placeholder="Second domain (optional)">
<input type="date" name="link_registered_1" title="Domain registration date, if known">
</div>
<p class="hint">Registration dates are checked against the post date — a domain
registered under 6 months before the post is a signal. Leave the date blank
if you do not know it; the app will say "not verifiable", never guess.</p>

<label for="account_type">Posting account</label>
<select id="account_type" name="account_type">%s</select>

<label for="age_months">Account age (months)</label>
<input type="number" id="age_months" name="age_months" min="0" placeholder="Leave blank if unknown">

<label for="has_photo">Profile photo?</label>
<select id="has_photo" name="has_photo">
<option value="">Unknown</option>
<option value="yes">Yes, it has one</option>
<option value="no">No profile photo</option>
</select>
<p class="hint">A stock-image or AI avatar counts as "yes" — it is a
fabrication sign for the fake-persona question below, not a missing photo.</p>

<label for="followers">Followers</label>
<input type="number" id="followers" name="followers" min="0" placeholder="Leave blank if unknown">
<label for="following">Following</label>
<input type="number" id="following" name="following" min="0" placeholder="Leave blank if unknown">
<label><input type="checkbox" name="generic_name" value="yes">
The account name is generic (e.g. a random-words handle)</label>

<h2>Judgment questions</h2>
<p class="sub">Tick yes only where you have evidence. The engine does not
guess these — an unticked box is a no.</p>
%s
<button type="submit">Score this post</button>
</form>
<h2>About Trace the Post</h2>
<p>Every day, posts try to shape what you believe — and it's hard to tell which ones are real. Trace the Post helps you check.</p>
<p>Paste a post, and it scores it against a published checklist of signals from documented influence operations: the language it uses, the outlets it links to, whether its wording matches a known operation, how new its account and linked domains are — and the techniques inside it, from loaded framing and unsourced claims to impersonation and fake personas.</p>
<p>Some things it checks on its own. The judgment calls, the ones that need a human eye, it asks you as plain questions, so you see the reasoning instead of getting a black-box verdict. Then you get your report: two clear scores, one for origin and one for manipulation, with every signal that fired listed right beside them.</p>
<p>No flat yes or no. No hidden verdict. Just the evidence, so you can judge for yourself.</p>
<p class="small">Test version, Nov 30, 2026. Unvalidated against the 40
hand-scored posts — see README.md. The domain-age signal is a candidate.</p>
</body></html>""" % (PAGE_CSS, lang_opts, account_opts, questions)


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
# Routes
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    return form_page()


def _opt_int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _build_post(form):
    """Turn the submitted form into an engine input dict."""
    links = []
    for i in range(2):
        domain = (form.get("link_domain_%d" % i) or "").strip()
        if domain:
            links.append({
                "domain": domain,
                "registered": (form.get("link_registered_%d" % i) or None),
            })
    manual = {}
    for code, _, _ in QUESTIONS:
        manual[code] = {
            "fired": form.get("m_%s" % code) == "yes",
            "evidence": (form.get("e_%s" % code) or "").strip(),
        }
    # A7 needs the distinct-fact confirmation: the question text already
    # asks for it, so a ticked A7 box means the user confirmed it.
    manual["A7"]["distinct_fact"] = manual["A7"]["fired"]

    has_photo = form.get("has_photo") or ""
    return {
        "text": form.get("text") or "",
        "original_language": form.get("original_language") or "en",
        "bio": "",
        "links": links,
        "post_date": (form.get("post_date") or None),
        "posting_history_available": manual["A6"]["fired"],
        "account": {
            "type": form.get("account_type") or "ordinary",
            "age_months": _opt_int(form.get("age_months")),
            "has_profile_photo": {"yes": True, "no": False}.get(has_photo),
            "followers": _opt_int(form.get("followers")),
            "following": _opt_int(form.get("following")),
            "generic_name": form.get("generic_name") == "yes",
        },
        "manual": manual,
    }


@app.post("/analyze", response_class=HTMLResponse)
async def analyze(request: Request):
    form = await request.form()
    post = _build_post(form)
    result = score_post(post)
    return report_page(build_report(post, result))


@app.post("/api/analyze")
async def api_analyze(request: Request):
    """JSON API: body is the engine input schema (see README.md)."""
    post = await request.json()
    result = score_post(post)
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
        "report": build_report(post, result),
    })


@app.get("/health")
def health():
    return {"status": "ok", "checklist": "v4"}
