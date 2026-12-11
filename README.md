# pulse-log

Polls a configured JSON source on a schedule and keeps encrypted snapshots of what changed.

- `poll.py` reads its source and key from repository secrets (`SOURCE_CONFIG`, `LOG_KEY`).
- `.github/workflows/poll.yml` runs it twice a day; each run stops by itself when nothing is active.
- `data/*.log` holds one encrypted line per change.
