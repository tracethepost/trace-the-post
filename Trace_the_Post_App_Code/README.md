# Trace the Post — test-version scoring engine (v4)

`trace_the_post.py` is the v4 checklist as code. It scores one post at a
time from a JSON input file and prints the v4-style report (Layer B first,
Layer A as supporting context, never a flat yes/no). The report ends with
"How this was checked" — a plain-language account of every check, so each
conclusion traces back to a check the reader can read about right there.

## How it works now (Dec 6, 2026 front-door rebuild)

The user pastes the POST TEXT and the app does the looking up. No
questionnaire up front. The engine decides on its own:

- **Links:** every URL/domain in the pasted text is pulled out
  automatically and run through the A4 state-media match.
- **Language:** A1 (Cyrillic / Russian) and A2 (CJK / Chinese) from the
  text itself.
- **Account:** the account name is checked against a small curated list
  of known official accounts — embassies (any name containing
  "embassy") and state-media outlets (RT, Sputnik, Xinhua, CGTN, Press
  TV, TASS, RIA, and equivalents). A match fires A7, with the evidence
  naming the match. A non-match never fires A7, and an outlet account
  linking to its own outlet is one fact, so A7 stays silent (A4 covers
  it) with a note saying so.
- **Domain age (A8):** registration dates are looked up live via RDAP
  (https://rdap.org, stdlib only, ~5s timeout). A failed or timed-out
  lookup is "not verifiable", never a guess.
- **Loaded wording (B1):** the text is scanned against a small curated
  word list. Two or more DISTINCT matches fire B1 on their own — that
  much loaded wording is the framing, not a stray word. One match alone
  is only a pre-flag: the matched word is shown and B1 fires only if
  the reader confirms it. On the quick-check page the loaded-wording
  question comes pre-ticked when B1 auto-fired, and unticking it
  overrides the auto-fire.
- **A5 wording match** stays a manual confirm (no corpus to match
  against automatically).
- **Screenshots (Dec 7, 2026):** when the post is a picture — a
  screenshot, a meme, a photo with words on it — the reader uploads
  the image and the app reads the words out of it (OCR.space free
  API) and scores those words like pasted text. The words it read are
  shown on the next page in an editable box, so misreads can be
  corrected before the report. If the words cannot be read, the app
  says so plainly and falls back to the pasted text — or asks the
  reader to type the text in. Images are processed in memory only and
  never saved; they are sent to OCR.space only to read the text.
- **Fact-checking (Dec 7, 2026):** the report pulls the checkable
  claims out of the post text — numbers, dates, quotes, named
  entities, causal claims ("X causes Y"), "X said Y" — and looks each
  one up against published fact-checkers (Google Fact Check Tools
  API). A verdict in the report always comes from a named
  fact-checker, with a link — the app never calls a post true or false
  on its own. No match means "no fact-check found". With no API key
  set, no live lookup runs: the report lists the claims with a
  one-click link to Google Fact Check Explorer for each one. The
  check runs on the final report text, so it covers words read out of
  a screenshot too.

After the automatic scores, the app asks at most three quick optional
confirms — unsourced claim (B2), impersonation (B3), fake persona
(B6) — plus the loaded-wording confirm, which appears only when the
pre-flag found loaded words (pre-ticked when two or more matched, so
B1 already counted — untick it to override), and one advanced
wording-match confirm (A5). All default to no; all are optional.
Account details (age, photo, followers) are one small optional group,
not required.

The post link the user gives is for reference only — the app never
opens or fetches it.

## Run it

```bash
cd ~/workspace/goals/social-media-source-provenance-tool/files/test-version
python3 trace_the_post.py --example > my_post.json   # copy the schema
# edit my_post.json, then:
python3 trace_the_post.py my_post.json
python3 trace_the_post.py my_post.json --json        # also print the raw result
python3 trace_the_post.py --selftest                 # logic tests
```

## Input schema

```json
{
  "text": "Post text as given.",
  "original_language": "en",
  "bio": "Posting account bio, if known.",
  "links": [{"domain": "example.com", "registered": "2024-08-20"}],
  "post_date": "2026-11-30",
  "post_url": "https://example.com/post/123",
  "posting_history_available": false,
  "account": {
    "name": "Russian Embassy in London",
    "type": "ordinary",
    "age_months": null,
    "has_profile_photo": null,
    "followers": null,
    "following": null,
    "generic_name": false
  },
  "manual": {
    "A3": {"fired": false, "evidence": ""},
    "A5": {"fired": false, "evidence": ""},
    "A6": {"fired": false, "evidence": ""},
    "A7": {"fired": false, "evidence": "", "distinct_fact": false},
    "B1": {"fired": false, "evidence": ""},
    "B2": {"fired": false, "evidence": ""},
    "B3": {"fired": false, "evidence": ""},
    "B4": {"fired": false, "evidence": ""},
    "B5": {"fired": false, "evidence": ""},
    "B6": {"fired": false, "evidence": ""}
  }
}
```

- `text`: the pasted post text. The engine pulls every link out of it
  itself and merges them with any `links` given here.
- `post_url`: the link to the post, for reference only — the engine
  never opens or fetches it.
- `account.name`: the account name or handle as it appears on the post.
  The engine checks it against known official accounts (embassies and
  state-media outlets) for A7. `account.type` is the type if the user
  knows it; it feeds the manual A7 claim, and the engine still applies
  the one-fact rule.
- `original_language`: ISO code of the post's original language
  ("ru", "zh", "fa", "en", ...). The engine detects Cyrillic / CJK script
  in the text itself, but the original language is the reliable signal —
  a translated post has no Cyrillic left in it.
- `links`: every external domain the post links to. `registered` is the
  domain's registration date (ISO) where documented; `null` where unknown.
  A link with no documented date is reported as A8 "not verifiable", never
  assumed either way. Platform domains (facebook.com, x.com, ...) are
  excluded from A8 automatically. With `--rdap` (CLI) or
  `"resolve_dates": true` (API), missing dates are looked up live via
  RDAP; a failed lookup stays "not verifiable".
- `account.type`: "ordinary", "embassy", "state_media_outlet",
  "government_official", "fake_outlet", "fake_persona", "government_agency".
  Only the three A7 types can fire A7.
- `manual`: judgment signals. Each needs `fired` plus an `evidence` note
  saying why. A7 also needs `distinct_fact` — true only when the account
  fact is distinct from any link fact (one fact cannot fire both A4 and
  A7). A5 fires only on a verbatim/near-verbatim match against published
  operation-report wording, and in a hand test only against a source other
  than the post's own source. Sharing a phrase, slogan, or narrative theme
  does NOT fire A5.
- `ocr_text`, `ocr_note`, `text_source`: set by the web app when the
  scored text came from an uploaded screenshot. `ocr_text` is the text
  read out of the image (as corrected by the reader on step 2);
  `text_source` is "typed", "screenshot", or "both"; `ocr_note` is a
  plain note when the screenshot could not be read. The report says so
  in plain words and shows the text it read. The JSON API accepts
  these fields too.

## What the engine decides itself vs what it asks

Automatic: link extraction from the text, A1 (Cyrillic / Russian), A2
(CJK / Chinese), A4 (state-media domain list), A7 (known-account match
on the account name), A8 (domain age under 6 months, via supplied dates
or a live RDAP lookup), C1 (account under 6 months), C2 (no profile
photo), C3 (tiny followers + huge following, or generic name). B1
auto-fires when two or more distinct loaded words or phrases match;
a single match is pre-flagged only (shown, never counted unless
confirmed).

Manual (human judgment, all optional in the web app): A3, A5, A6, A7
(when the account is a government official, or the type is known but
the name does not match the list), B1 (confirm a single match, or
override an auto-fire), B2, B3, B4, B5, B6. The web app asks at most
three quick confirms (B2, B3, B6), plus the B1 confirm when the
pre-flag found loaded words, and the A5 advanced confirm.

## The web app (app.py)

A paste-the-post form wired to the engine. Two steps: paste the text
(step 1), the app scores everything it can on its own and shows a short
optional quick check (step 2), then the full report. Built and tested
locally Nov 30, 2026 (form POST and JSON API both verified: a state-media-linked post with two judgment questions ticked scored B 6 High / A 3 Medium; an ordinary post scored 0/0). Rebuilt Dec 6, 2026: the
~10-question form is gone; the app now works from the pasted text.
Screenshots added Dec 7, 2026: step 1 takes an optional image upload
(PNG/JPG, max 5 MB); the app reads the words out of it and scores
those, showing the words it read for correction on step 2.

Screenshot OCR runs on the OCR.space free API — verified Dec 7, 2026
from https://ocr.space/ocrapi: free plan 25,000 requests/month, 500
requests/day per IP, 1 MB file-size limit; endpoint POST
https://api.ocr.space/parse/image. The app sends the API key in the
`OCR_SPACE_API_KEY` environment variable when set, and otherwise uses
OCR.space's documented public demo key ("helloworld") — no private key
is ever hardcoded, and local testing works without a key. Images over
the free plan's 1 MB limit are shrunk in memory first (Pillow:
downscale to at most 2000 px on the long side, JPEG quality 85, then
lower if still too big). Uploaded images are processed in memory only
and never saved to disk; they are sent to OCR.space only to read the
text.

```bash
cd ~/workspace/goals/social-media-source-provenance-tool/files/test-version
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

Endpoints: `GET /` (form), `POST /analyze` (automatic scores + quick
check), `POST /report` (final report), `POST /api/analyze` (JSON API,
same input schema as the engine, plus `"resolve_dates": true` for live
RDAP lookups), `GET /health`. Dependencies are in `requirements.txt`
(fastapi, uvicorn, python-multipart — installed in `.venv/`).

## Fact-checking (Dec 7, 2026)

The report adds a "What the sources say" section. It works in three
steps, all in `trace_the_post.py`:

1. **Extract claims** — `extract_claims(text)` pulls the checkable
   factual claims out of the post text with rules only (stdlib, no
   AI): numbers, dates, quotes, named entities, causal claims ("X
   causes Y"), "X said Y". Questions, calls to action ("Share this!"),
   pure slogans, and opinion-only sentences are dropped. At most 5
   claims per post — the 5 MOST checkable, ranked numeric first, then
   dates, then named entities, then causal/speech claims, in original
   text order. Sentence splitting is abbreviation-aware ("vs.", "Dr.",
   "U.S.", "e.g." never split a sentence).
2. **Look them up** — `search_fact_checks(claim, api_key)` queries the
   Google Fact Check Tools API (`GET
   https://factchecktools.googleapis.com/v1alpha1/claims:search`,
   key as the `key` query parameter, `pageSize` 3, ~10s timeout) and
   parses the matching reviews: publisher name, title, textualRating,
   and url. `check_claims(text, api_key)` runs this for every
   extracted claim.
3. **Report what was found** — `build_factcheck_section(factcheck)`
   lists each claim with what a published fact-checker said about it,
   or "no fact-check found", or "not checked" with a one-click link to
   Google Fact Check Explorer for that claim.

**The rule that matters:** a verdict in the report always comes from a
published fact-checker, shown with the fact-checker's name and a link.
The app never stamps "true" or "false" on its own. No match means "no
fact-check found" — that is honest, not a failure: most claims in
ordinary posts have never been fact-checked by anyone.

### Turning on live lookups — FACTCHECK_API_KEY

The API is free with a Google Cloud API key (reported free quota
~10,000 queries/day). No key is bundled, and there is no public demo
key for this API, so without one the app runs in no-key mode (claims
listed + search links, no live lookups).

1. Go to the Google Cloud console (console.cloud.google.com) and
   create a project (or pick an existing one).
2. Enable the **Fact Check Tools API** for that project (APIs &
   Services → Library → search "Fact Check Tools" → Enable).
3. Create an API key (APIs & Services → Credentials → Create
   Credentials → API key). Restricting the key to the Fact Check Tools
   API is good practice.
4. Set it as an environment variable where the app runs. On Render:
   the service → Environment → add `FACTCHECK_API_KEY` with the key
   as the value, then redeploy. Locally: `FACTCHECK_API_KEY=... .venv/bin/uvicorn app:app ...`.
5. The app reads the key at report time (`factcheck_api_key()`).
   Nothing about the key is ever shown in a report or a page.

### Limits

- **Only claims someone has already fact-checked get a verdict.**
  The API searches published fact-checks (ClaimReview markup from
  fact-checkers such as Snopes, PolitiFact, Reuters Fact Check). A
  brand-new or obscure claim returns "no fact-check found" — the app
  does not then go and verify it itself.
- **Claim extraction is rules-based, not understanding.** It can miss
  a claim phrased unusually, keep a sentence that is not really a
  claim, or (rarely) merge two sentences when one genuinely ends on
  an abbreviation ("...in the U.S. She left."). At most 5 claims per
  post — the 5 most checkable, ranked numeric first. Very short bare
  claims with no number, date, name, or quote ("Vaccines cause
  autism.") can still be missed.
- **Fact-check verdicts only cover ClaimReview-marked fact-checks.**
  The API searches published fact-checks with ClaimReview markup
  (Snopes, PolitiFact, Reuters Fact Check, and equivalents). Journal
  critiques and news reporting are NOT in it — so a published
  methodological critique (for example the 2026 Clinical Infectious
  Diseases appraisal of the Henry Ford vaccinated-vs-unvaccinated
  data) will never appear as a verdict, even when it directly bears
  on the post's claims. "No fact-check found" means no fact-checker
  has ruled on it in that database, not that the claim is sound.
- **One verdict per claim is shown as the fact-checker's rating**,
  verbatim (e.g. "False", "Mostly False", "Missing Context"). The app
  does not combine or re-grade ratings, and it does not decide between
  fact-checkers that disagree — if more than one review matches, up to
  3 are listed with their links.
- **Lookups need the network and the key.** A failed lookup is a plain
  error in the report with the search link as the fallback, never a
  silent zero. Each report makes at most one API call per claim
  (at most 5).

## v5 (Dec 7, 2026)

Built after the first real-post test of the v4 fact-check layer. A
Facebook post (David J Harris Jr., Nov 30, 2026 — the
Hulscher/Henry Ford vaccinated-vs-unvaccinated numbers) scored A 0 /
B 0 with all 5 checked claims "no fact-check found", even though its
causal conclusion is unsupported. Three defects, three fixes:

1. **Claim picking.** `extract_claims` took the FIRST 5 claims in
   order, so the headline and the hype quote consumed the slots and
   the specific numeric claims (asthma 553% higher, autism 180%
   higher) were never looked up. It now keeps the 5 MOST checkable
   claims — ranked numeric first, then dates, then named entities,
   then causal/speech claims — in original text order. Sentence
   splitting is abbreviation-aware (`_split_sentences`): "vs.",
   "Dr.", "U.S.", "e.g.", "i.e.", "etc." and initials never split a
   sentence, so a quote no longer breaks in two at "vs.".
2. **Query normalization.** `search_fact_checks` sent each claim
   verbatim — long sentences with quotes, caps, "BREAKING:" prefixes
   and list markers ("- "), which match poorly against how
   fact-checkers phrase claims. `normalize_factcheck_query` now strips
   surrounding quotes, a leading BREAKING label, and list markers,
   collapses whitespace, and caps the query at ~120 characters at a
   word boundary. The claim shown in the report stays verbatim; only
   the sent query is normalized, and it is returned as `"query"` in
   the lookup result so tests can assert it.
3. **B1 loaded framing auto-fires.** B1 never fired on its own: the
   pre-flag only listed matched words and B1 needed a human confirm
   the automated path never gives — so "bombshell", "BREAKING", "how
   long can they ignore this?" scored zero. The word list is widened
   modestly ("bombshell", "explosive", "shocking", "they're hiding",
   "ignore this") and B1 now AUTO-FIRES when two or more DISTINCT
   loaded words/phrases match, with the matched words as evidence. A
   single match stays a pre-flag (fires only on confirm). On the
   quick-check page the B1 question comes pre-ticked when B1
   auto-fired and unticking it overrides the auto-fire
   (`b1_override`); the API path fires it automatically. The
   "How this was checked" section says plainly that B1 fired because
   the loaded words matched.

The checklist itself is unchanged (still v4 — the "checklist" string
in `/health` stays `"v4"`); these are engine fixes, not new signals.
174 logic tests pass (141 v4 tests, one updated for the intentional
B1 behavior change, plus 33 new). Regression guard: none of the 20
ordinary Maine posts from the hand tests auto-fires B1 — verified by
`TestOrdinaryPostsRegression`, which reads the hand-test files
directly.

**Remaining honest limit:** the Fact Check Tools API only covers
ClaimReview-marked fact-checks. Journal critiques and news reporting
still will not appear as verdicts — for example the 2026 Clinical
Infectious Diseases critique that found unequal follow-up and
uncontrolled confounding in the Henry Ford data, or Henry Ford's own
statement that its draft failed internal review. A post can therefore
still come back "no fact-check found" on claims that published
experts have already rebutted elsewhere.

## Known limits (carried over from v4)

- **Unvalidated.** The engine has logic tests only. The validation run
  against the 40 hand-scored posts could not happen — the test dataset
  build was stopped Nov 30, 2026. Do not claim it reproduces the hand
  scores until that run exists.
- **A8 is a candidate.** One documented fire in either hand-test round.
  The three round-2 clone domains (foxnews.in, washingtonpost.pm,
  rrn.media) have no documented registration dates.
- **A4's list is conservative.** InfoBRICS and operation-run fake outlets
  are NOT on the state-media list — that ambiguity is unresolved, and the
  engine does not guess.
- **A2 cannot tell Simplified from Traditional Chinese** from a short
  text; it fires on CJK script / Chinese original language and says so.
- **C3's ratio thresholds are engine defaults** (followers <= 20,
  following >= 100 and >= 5x followers). The checklist gives no numbers.
- **The C-cap (max 4 into Layer A) can never bind**: C1+C2+C3 sum to at
  most 4 anyway. It is implemented because the checklist states it.
- **A7 auto-match is name-based.** It catches accounts whose name says
  what they are (embassies, RT, Sputnik, Xinhua, CGTN, Press TV, TASS,
  RIA, and equivalents). A government official's account has no reliable
  name pattern and stays a manual input. A state-linked account that does
  not name itself is not identified — the app says so rather than
  guessing.
- **RDAP lookups depend on the network and the registry.** A failed or
  timed-out lookup is "not verifiable", never a guess. At most 5 lookups
  per post, only when a post date is given.
- **B1 is a curated word list, not a judgment.** It shows loaded
  words found in the text; two or more distinct matches fire B1 on
  their own, one match fires only if the reader confirms, and the
  reader can uncheck an auto-fire they disagree with. Ordinary
  reporting words are deliberately left off the list. Verified: none
  of the 20 ordinary Maine posts from the hand tests auto-fires B1.
- **OCR can misread.** The text the app reads out of a screenshot is
  shown for correction before scoring, and the report shows the text
  it read. Blurry, handwritten, or heavily stylized text may fail
  outright — then the app says so and asks the reader to type the
  text in. The free OCR plan caps files at 1 MB (the app shrinks
  larger images first) and 500 requests/day per IP; a busy day could
  hit the cap, and the app reports that as a plain failure, never a
  silent zero.
- **aljazeera.com and trtworld.com** are on the A4 list as state-funded
  broadcasters. They are editorially independent in practice in ways RT
  and Sputnik are not; if the list is ever used for live scoring, revisit
  whether they belong. Flagged here, not decided.
