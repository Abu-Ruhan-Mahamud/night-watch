# Night Watch: BYTE CITY AI Hackathon (RUET CSE Fest 2K27)

Real-time rule engine service. `GET /health`, `POST /decide`.

## Layout
- `app/main.py`: HTTP routes, JSON parsing, 400 errors (incl. UNKNOWN_SESSION / UNKNOWN_ACCOUNT)
- `app/validate.py`: field/type validation per event type
- `app/session.py`: per-night state, seq reordering, gap timeout, duplicates, 409s
- `app/pipeline.py`: decision pipeline (§10.2), ACKs, 422 on compile failure, analyst verdicts
- `app/ledger.py`: balances, holds, freezes, hourly hold capacity
- `app/features.py`: built-in facts and `f.*` features
- `app/rules.py`: English rule compiler + evaluator

## Run
    pip install -r requirements.txt
    uvicorn app.main:app --port 8000 --workers 1   # one worker: state is in memory

## Test
    python -m tests.run_night0 path/to/Night_Watch_Night_0.json
    python -m tests.run_gap

## Deploy
Docker image (`Dockerfile`) or Render blueprint (`render.yaml`). Set `ANTHROPIC_API_KEY`.
Must run as a single instance with a single worker.
