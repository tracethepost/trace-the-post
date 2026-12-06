# Trace the Post — test-version scoring engine (v4)

`trace_the_post.py` is the v4 checklist as code. It scores one post at a
time from a JSON input file and prints the v4-style report (Layer B first,
Layer A as supporting context, never a flat yes/no).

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
  "posting_history_available": false,
  "account": {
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

- `original_language`: ISO code of the post's original language
  ("ru", "zh", "fa", "en", ...). The engine detects Cyrillic / CJK script
  in the text itself, but the original language is the reliable signal —
  a translated post has no Cyrillic left in it.
- `links`: every external domain the post links to. `registered` is the
  domain's registration date (ISO) where documented; `null` where unknown.
  A link with no documented date is reported as A8 "not verifiable", never
  assumed either way. Platform domains (facebook.com, x.com, ...) are
  excluded from A8 automatically.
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

## What the engine decides itself vs what it asks

Automatic: A1 (Cyrillic / Russian), A2 (CJK / Chinese), A4 (state-media
domain list), A8 (domain age under 6 months), C1 (account under 6 months),
C2 (no profile photo), C3 (tiny followers + huge following, or generic
name).

Manual (human judgment): A3, A5, A6, A7, B1, B2, B3, B4, B5, B6.

## The web app (app.py)

A paste-a-post form wired to the engine. Built and tested locally Nov 30,
2026 (form POST and JSON API both verified: a state-media-linked post with
two judgment questions ticked scored B 6 High / A 3 Medium; an ordinary
post scored 0/0).

```bash
cd ~/workspace/goals/social-media-source-provenance-tool/files/test-version
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

Endpoints: `GET /` (form), `POST /analyze` (report page),
`POST /api/analyze` (JSON API, same input schema as the engine),
`GET /health`. Dependencies are in `requirements.txt`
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
- **aljazeera.com and trtworld.com** are on the A4 list as state-funded
  broadcasters. They are editorially independent in practice in ways RT
  and Sputnik are not; if the list is ever used for live scoring, revisit
  whether they belong. Flagged here, not decided.
