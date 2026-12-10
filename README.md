# Night Watch: BYTE CITY AI Hackathon (RUET CSE Fest 2K27)

A real-time rule engine for Byte City Bank. It exposes `GET /health` and `POST /decide`.

Live service: https://night-watch-jkqz.onrender.com

## Architecture

The service is a single Python process (Starlette + uvicorn). Every night's state lives in memory, keyed by `session_id`.

| File | Role |
| --- | --- |
| `app/main.py` | Routes and JSON parsing. Returns `MALFORMED_JSON`, `UNKNOWN_SESSION` and `UNKNOWN_ACCOUNT` (400). |
| `app/validate.py` | Per-type field checks: `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`. A 400 changes no state and does not use up its seq. |
| `app/session.py` | Puts each night back in seq order. Events above a gap are buffered and their requests wait. The gap clock starts when the first later event arrives. After `gap_timeout_ms`, every missing seq below the lowest buffered one is given up at once, and a late copy of it gets 409 `STALE_SEQ`. A duplicate replays the first answer, even after a rules change, and an in-flight duplicate shares the same answer. Same seq with a different payload gets 409 `PAYLOAD_MISMATCH`. |
| `app/pipeline.py` | Runs the decision pipeline (Problem Statement §10.2): credit incoming money → frozen account → funds → rules → hold capacity → freeze → apply. Also handles ACKs, 422 `COMPILATION_FAILED` and analyst verdicts. |
| `app/ledger.py` | Available balance, holds (reserved until FRAUD releases them or LEGIT captures them, with the INTERNAL credit on LEGIT), freezes, and hold capacity per Dhaka clock hour (never refilled). |
| `app/features.py` | The built-in facts and every `f.*` feature in the keyword table, computed from the night's processed history. If the event has no value for a feature's key, the feature is missing and reported as `null`. |
| `app/rules.py`, `app/rule_*.py` | Rule compiler and evaluator. A deterministic pattern parser (`rule_fallback.py`, `rule_parser.py`) turns the desk's English into condition trees, using the keyword table. No API key or network access is needed. |

## Design choices and guesses

- **Rule precedence (organizer clarification):** the strictest matched decision wins (DECLINE > HOLD > APPROVE). `matched_rules` lists every matched rule in evaluation order. `reason_codes` lists only the reasons of matched rules whose decision equals the winning decision, deduplicated. `NONE` is dropped when a fraud reason is also present (our guess). Freezing comes only from matched DECLINE rules. If nothing matches, the ruleset default is used.
- **Rules the parser can't read:** such a rule is left out and the update still gets an ACK, because 422 is never the expected answer. A guard rejects nonsense trees, such as a numeric comparison on a text fact, instead of running them. Set `NW_STRICT_COMPILE=1` to answer 422 instead.
- **`facts`:** lists every fact read by an enabled rule of the live ruleset, never `event.*`, with `null` for missing values. It is left out on incoming credits, which the spec allows.
- **Duplicates:** compared ignoring `received_at`.
- **FRAUD verdict on a transfer:** marks its payee as `counterparty.confirmed_fraud`, but only if that transfer was actually processed.
- **Wording mappings:** "2 or more MFS cash-outs in the 60 minutes" maps to `f.cash_count_60m`, which is per customer; each customer has exactly one account. "Ever paid this payee before" maps to `counterparty.is_new` with the value flipped.
- **Optional LLM path (`rule_llm.py`):** off unless `ANTHROPIC_API_KEY` is set. The deployed service does not use it.

## Run

    pip install -r requirements.txt
    uvicorn app.main:app --port 8000 --workers 1

Use exactly one worker and one instance, because all state is in memory. On Render's free tier, keep a 5-minute ping to `/health` running (for example with cron-job.org). Otherwise the service sleeps after 15 idle minutes, and a restart loses any night in progress.

## Tests

Run these from the repo root:

    python -m tests.run_night0 path/to/Night_Watch_Night_0.json   # official Night 0
    python -m tests.run_ordering        # ordering, gaps, duplicates, ledger, verdicts, capacity
    python -m tests.run_features        # built-in facts and f.* features
    python -m tests.run_shell           # validation, isolation, facts shape, rush of 30 debits
    python -m pytest tests/test_rules.py tests/test_phrasings.py   # compiler
    python -m tests.run_practice [suite.json] [--strict] [--url BASE]   # practice suites in tests/practice
    python -m tests.replay_extra        # replays the no-expectation sets (extra_*.json)

The practice suites are unofficial. Where one disagreed with the PDFs, we followed the PDFs. By default, `run_practice` ignores the `facts` differences that the spec allows (an empty or absent `facts` on incoming credits, and `null` for missing facts); `--strict` compares exactly.

## Deploy

`Dockerfile` and the Render blueprint `render.yaml` (free plan, Singapore). Render redeploys on every push to `main`.
