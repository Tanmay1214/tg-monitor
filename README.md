# tg-monitor

Telegram monitoring service for approved public channels. **Status: M0–M3
implemented.**

- **M0:** seed ingestion, risk-export validation, canonicalization,
  deduplication and the admission gate.
- **M1:** SQLite storage, approved-candidate resolution and checkpointed
  Telethon backfill.
- **M2:** incremental sync, offline edit/delete rescan, live events,
  tombstones, media hashing and alerts.
- **M3:** deterministic alert rules, optional media archive, JSONL export
  and the interval scheduler.

No UI and no risk scoring. Monitoring requires a supplied entity score,
`monitoring_eligibility=true`, and an approved Telegram candidate.

## Scope

Inputs:

1. Seed CSV — the suspect repository export with the 11 columns:
   `Acknowledgement No`, `crime aditional information`, `State`, `District`,
   `Police Station`, `Id Number`, `ID Name`, `Category`, `Sub Category`,
   `Suspect Name`, `Date`.
2. Risk export — `risk_manifest.json` + the 17-column `risk_scores.csv`
   (`risk-export/1`, entity-level).

Outputs (under `--out`, default `local/`, gitignored):

- `candidates.jsonl` — one record per unique candidate with gate status
- `aggregate.json` — counts only; safe to share

The risk service never recomputes scores. It stores the supplied score,
selects the latest `scoredAt` for gating, and keeps all versions for audit.

## Run

From this directory:

```powershell
python -m tgmonitor ingest `
  --manifest "C:\path\to\risk_manifest.json" `
  --scores   "C:\path\to\risk_scores.csv" `
  --seed     "C:\path\to\Suspect_Repository.csv" `
  --out      local\m0
```

Optional parity check against the producer's join report:

```powershell
python -m tgmonitor ingest ... --compare-join "C:\path\to\join_report.csv"
```

The command prints aggregate JSON only. Raw handles stay in the local
`candidates.jsonl` and are never printed.

## Gate statuses

```text
ambiguous_platform     bare handle with no single platform
unsupported_format     unparseable seed value
unscored               parsed entity with no supplied score
archived               score below archive threshold
review                 score in review band
blocked_role           victim / complainant / witness / informant
blocked_eligibility    manifest monitoring_eligibility is false
unsupported_platform   scored non-Telegram entity
monitor_candidate      Telegram + eligible role + score >= monitor threshold
priority_candidate     same, score >= priority threshold
```

Role filtering runs before platform and score checks. A victim handle is never
monitored even with a high score.

## M1 auth, resolution and backfill

```powershell
Copy-Item .env.example .env
# edit .env: TG_API_ID, TG_API_HASH, TG_PHONE
python -m pip install -r requirements.txt

python -m tgmonitor auth login
python -m tgmonitor auth status
python -m tgmonitor lookup @telegram
```

`auth login` prompts for the Telegram code and, if enabled, the 2FA password.
The session is written to `local/session/tgmonitor.session` (gitignored).
Neither the credentials nor the session are printed or committed.

Ingest into SQLite:

```powershell
python -m tgmonitor ingest ... --db local\tgmonitor.sqlite3
```

Resolve only `monitor_candidate` / `priority_candidate` Telegram rows:

```powershell
python -m tgmonitor resolve --db local\tgmonitor.sqlite3
```

Backfill every resolved channel, 100 messages per channel:

```powershell
python -m tgmonitor backfill --db local\tgmonitor.sqlite3 --limit 100
```

Backfill resumes from `channels.backfill_cursor`; re-runs are idempotent at the
`(entity_id, message_id)` level and create a version row when text/media changes.
A live smoke resolved `@telegram` and stored 5 messages, then stored the next
5 on a second run with the backfill cursor moving from 456 to 451.

## M2 incremental sync and live events

```powershell
# fetch only messages newer than channels.latest_message_id
python -m tgmonitor incremental --db local\tgmonitor.sqlite3

# also re-fetch the last 200 messages to catch offline edits/deletes
python -m tgmonitor incremental --db local\tgmonitor.sqlite3 --rescan 200

# live new/edit/delete worker; stop with Ctrl+C
python -m tgmonitor watch --db local\tgmonitor.sqlite3

# optional media SHA-256 (downloads to a temp file, hashes, deletes)
python -m tgmonitor watch --db local\tgmonitor.sqlite3 --media hash
```

Behavior:

- `backfill` walks older history and advances `backfill_cursor`.
- `incremental` fetches messages newer than `latest_message_id`.
- `--rescan N` compares the latest N posts with the DB; missing IDs become
  tombstones, changed text/media creates a new `post_versions` row.
- `watch` handles `NewMessage`, `MessageEdited`, `MessageDeleted` through one
  writer queue.
- New/edited posts matching alert rules create `alerts` rows; deleted posts
  create tombstones and deletion alerts.
- Media hashing is opt-in (`--media hash`); files are never archived in that
  mode, only hashed.

## M3 alerts, export and scheduling

Alert rules are deterministic keyword/regex rules in `tgmonitor/alerts.py`.
Override with `--rules local/alert-rules.json`:

```json
{"rules": [{"id": "custom", "severity": "high", "keywords": ["needle"]}]}
```

```powershell
# archive media bytes under local/media/<entity>/<message>.<ext>
python -m tgmonitor incremental --db local\tgmonitor.sqlite3 --rescan 200 --media archive

# export for downstream/OCR; files are posts.jsonl, channels.jsonl,
# alerts.jsonl, media_manifest.jsonl, manifest.json
python -m tgmonitor export --db local\tgmonitor.sqlite3 --out local\export

# one scheduler cycle (for Task Scheduler) or a long-running loop
python -m tgmonitor schedule --db local\tgmonitor.sqlite3 --once
python -m tgmonitor schedule --db local\tgmonitor.sqlite3 --interval 300 --rescan 200
```

The scheduler holds `local/scheduler.lock`; a second instance exits with an
error. For Windows, point Task Scheduler at the `--once` command and use a
5-minute trigger, or run the long-lived loop at logon.

## Data policy

- The masked seed, join reports and candidate JSONL stay in `local/`.
- No real identifiers in git, logs, tests or chat.
- Tests use the synthetic five-row fixture in `tests/fixtures/`.
- Telethon session files and media are gitignored.

## Tests

```powershell
python -m unittest discover -s tests -t . -v
```

46 tests pass; all use synthetic fixtures. No live Telegram account is needed
for the suite.

## Current M0 result (local masked seed, 2026-11-28)

- 450 seed rows → 441 raw unique entity-complaint pairs; 9 duplicate rows.
- One canonical merge (two raw forms under one Ack) → 440 canonical links.
- Row-level parse matches the producer join report after its relaxation:
  139 parsed, 79 ambiguous, 232 unsupported.
- Platform counts match: Telegram 23, Instagram 106, Facebook 41, YouTube 13,
  X 1, UPI 3, unknown 263.
- Risk input: 0 rows, 0 matched.
- Gate after canonical dedupe: 138 unscored, 75 ambiguous, 227 unsupported;
  no candidate is monitorable because `monitoring_eligibility=false` and no
  scores exist.

`risk_band` from the producer is stored for display only; the gate derives its
own status from `risk_score` + `monitoring_eligibility` + role.

## Next

M3 is complete. Remaining optional work:

- alert routing to email/chat/dashboard instead of JSONL polling
- OCR worker consuming `media_manifest.jsonl`
- HTTP/API wrapper for an existing console
- retention/redaction tooling for long-running deployments
- non-Telegram platform adapters (Instagram/Facebook/YouTube/ShareChat)
