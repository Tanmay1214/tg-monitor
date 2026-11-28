# Handoff: tg-monitor

A small, auditable Telegram collection service for approved public channels.
It consumes a supplied risk/entity list, resolves only gate-approved Telegram
candidates, backfills history, then keeps new/edited/deleted posts and exports
them for a downstream analysis system.

Repository: https://github.com/Tanmay1214/tg-monitor

## Status

| Milestone | Delivered |
|---|---|
| M0 | seed ingest, canonicalization, dedupe, risk-export validation, admission gate |
| M1 | SQLite storage, approved-candidate resolution, checkpointed backfill |
| M2 | incremental sync, offline edit/delete rescan, live events, tombstones, media hashing, alerts |
| M3 | alert rules, media archive, JSONL export, scheduler, single-instance lock |

No UI. No risk scoring. No automatic monitoring without a supplied score and
`monitoring_eligibility=true` and an approved Telegram candidate.

## Current state

- 450-row masked seed → 441 raw `(Ack, Id Number)` pairs → 440 canonical links.
- Row-level parse: 139 parsed, 79 ambiguous, 232 unsupported.
- Zero verified entity scores, so zero approved candidates and zero channels.
- Live Telethon smoke on a synthetic `@telegram` target: resolved, backfilled
  10 posts, incremental/backfill resume, live watch started cleanly.
- Tests: 46 passing.

## Layout

```text
tgmonitor/
  config.py      .env loading, secret validation
  auth.py        login / status / logout / lookup
  client.py      Telethon factory
  normalize.py   conservative URL/handle/phone/UPI parsing
  risk.py        risk-export/1 manifest + 17-column validation
  gate.py        role + platform + score + eligibility gate
  ingest.py      seed → candidates → dedupe → gate → optional SQLite import
  db.py          SQLite schema, migrations, posts/versions/tombstones/alerts
  sync.py        resolve, backfill, incremental, rescan, live watch, media
  alerts.py      deterministic keyword/regex rules
  export.py      JSONL + media manifest for downstream
  scheduler.py   interval runs with a single-instance lock
tests/           synthetic fixtures only
```

## Setup

```powershell
cd tg-monitor
Copy-Item .env.example .env   # TG_API_ID, TG_API_HASH, TG_PHONE
python -m pip install -r requirements.txt
python -m tgmonitor auth login
python -m tgmonitor auth status
python -m tgmonitor lookup @telegram
```

The session is `local/session/tgmonitor.session`; `.env`, `local/`, media and
exports are gitignored. Never commit them.

## Run

```powershell
# ingest seed + risk export, optionally into SQLite
python -m tgmonitor ingest `
  --manifest risk_manifest.json --scores risk_scores.csv `
  --seed Suspect_Repository.csv --out local\m0 --db local\tgmonitor.sqlite3

# resolve only monitor/priority candidates
python -m tgmonitor resolve --db local\tgmonitor.sqlite3

# history, then new messages, then edits/deletes, then live events
python -m tgmonitor backfill --db local\tgmonitor.sqlite3 --limit 500
python -m tgmonitor incremental --db local\tgmonitor.sqlite3 --rescan 200
python -m tgmonitor watch --db local\tgmonitor.sqlite3

# optional media bytes + hashes
python -m tgmonitor watch --db local\tgmonitor.sqlite3 --media archive

# exports for downstream
python -m tgmonitor export --db local\tgmonitor.sqlite3 --out local\export

# scheduler: one cycle for Task Scheduler, or a loop
python -m tgmonitor schedule --db local\tgmonitor.sqlite3 --once --rescan 200
python -m tgmonitor schedule --db local\tgmonitor.sqlite3 --interval 300 --rescan 200
```

## Admission rules

```text
role victim/complainant/witness/informant → blocked_role
platform != telegram                      → unsupported_platform
no score                                  → unscored
score < archive threshold                 → archived
score in review band                      → review
score >= monitor and eligibility=false    → blocked_eligibility
score >= monitor, eligible role, eligible → monitor_candidate / priority_candidate
```

`risk_band` is producer-advisory and never gates. Scores are never recomputed.

## Security

- One authorized official account; no account rotation.
- Public channels by default; no auto-join, no private DMs, no member lists.
- Session/credentials local only; revoke via Telegram Settings → Devices if leaked.
- Evidence hashes and timestamps are stored; media archive is opt-in.
- Hard stop on illegal media: do not archive it; follow escalation policy.

## Limits

- Telegram only. Other platforms are stored as unsupported candidates.
- No perceptual image similarity; media digest equality only.
- No OCR engine; `media_manifest.jsonl` is the OCR handoff.
- No UI, API, or approval console; CLI + SQLite + JSONL.
- No real entity scores yet; nothing is monitored from the masked seed.
- Telegram account limits/FloodWait still apply.

See [docs/INTEGRATION.md](docs/INTEGRATION.md) for plugging the export into a
SkyNet-style normalized pipeline.
