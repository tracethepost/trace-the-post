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
  word list. A match is a PRE-FLAG only — the matched words are shown
  and B1 fires only if the user confirms.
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

After the automatic scores, the app asks at most three quick optional
confirms — unsourced claim (B2), impersonation (B3), fake persona
(B6) — plus the loaded-wording confirm, which appears only when the
pre-flag found loaded words, and one advanced wording-match confirm
(A5). All default to no; all are optional. Account details (age,
photo, followers) are one small optional group, not required.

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
photo), C3 (tiny followers + huge following, or generic name). B1 is
pre-flagged only (loaded words found are shown, never counted).

Manual (human judgment, all optional in the web app): A3, A5, A6, A7
(when the account is a government official, or the type is known but
the name does not match the list), B1 (confirm only), B2, B3, B4, B5,
B6. The web app asks at most three quick confirms (B2, B3, B6), plus
the B1 confirm when the pre-flag found loaded words, and the A5
advanced confirm.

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
- **B1 pre-flag is a curated word list, not a judgment.** It shows
  loaded words found in the text; B1 fires only if the user confirms.
  Ordinary reporting words are deliberately left off the list.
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
