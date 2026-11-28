# Integrating tg-monitor with a SkyNet-style pipeline

`tg-monitor` is a **source collector**, not an analyzer. It should feed the
analysis system a normalized batch, not share its SQLite database or session.

## Recommended boundary: exported JSONL → normalized batch

Run on a schedule or after a backfill:

```powershell
python -m tgmonitor export --db local\tgmonitor.sqlite3 --out local\export
```

Files:

| File | Use |
|---|---|
| `posts.jsonl` | one current post per line; source evidence |
| `channels.jsonl` | monitored channel metadata and sync state |
| `alerts.jsonl` | rule matches and tombstones |
| `media_manifest.jsonl` | media paths + SHA-256 for OCR |
| `manifest.json` | export version and counts |

### Field mapping to a normalized batch

A SkyNet-style normalized payload expects:

```text
version, datasetId, mode, counts{seen,accepted,duplicates,invalid,skipped}, posts[]
post: id, sourceId, sourceLabel, nativeId, platform, postedAt, text, sha256, media[]
optional: editedAt, forwardedFrom
```

Mapping:

| Export field | Normalized field |
|---|---|
| `posts[].id` (`tg:<channel>:<message>`) | `id` |
| `posts[].sourceId` (`tg:<channel>`) | `sourceId` |
| `posts[].sourceLabel` | `sourceLabel` |
| `posts[].nativeId` | `nativeId` |
| `posts[].platform` (`telegram`) | `platform` |
| `posts[].postedAt` | `postedAt` |
| `posts[].text` | `text` |
| `posts[].sha256` | `sha256` (already the UTF-8 evidence-text digest) |
| `posts[].media[].path` / `.sha256` | `media` entries |
| `posts[].forwardedFrom` | `forwardedFrom`, only when present |
| `posts[].version > 1` | optionally `editedAt = fetchedAt` |
| `deletedAt` | **exclude deleted rows** from the normalized batch |

Recommended adapter:

```python
import json
from pathlib import Path

def build_batch(export_dir: str | Path, dataset_id: str) -> dict:
    posts = []
    for line in (Path(export_dir) / "posts.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("deletedAt"):
            continue  # tombstones stay in tg-monitor for audit
        post = {
            "id": row["id"],
            "sourceId": row["sourceId"],
            "sourceLabel": row["sourceLabel"],
            "nativeId": row["nativeId"],
            "platform": row["platform"],
            "postedAt": row["postedAt"],
            "text": row["text"],
            "sha256": row["sha256"],
            "media": [
                {"path": item["path"], "sha256": item["sha256"]}
                for item in row["media"]
                if item.get("path") and item.get("sha256")
            ],
        }
        if row.get("forwardedFrom"):
            post["forwardedFrom"] = row["forwardedFrom"]
        posts.append(post)

    count = len(posts)
    return {
        "version": "1.0.0",
        "datasetId": dataset_id,
        "mode": "import",
        "counts": {
            "seen": count,
            "accepted": count,
            "duplicates": 0,
            "invalid": 0,
            "skipped": 0,
        },
        "posts": posts,
    }
```

Save the adapter as `local/tg_adapter.py`, build the batch, then validate and
analyze with the downstream contract:

```powershell
python -c "import json, sys; sys.path.insert(0, 'local'); import tg_adapter; from pathlib import Path; Path('local/tg-batch.json').write_text(json.dumps(tg_adapter.build_batch('local/export', 'tg-2026-11-29')), encoding='utf-8')"
python contracts/check.py normalized local\tg-batch.json
python -m pipeline --input local\tg-batch.json --output local\snapshot.json
```

Replace `local/tg_adapter.py` with your adapter module; do not copy the snippet
into production without adapting the dataset ID and media-root policy.

## What not to assume

- **Do not count deleted posts as accepted evidence.** Keep tombstones in
  `tg-monitor` for audit; exclude them from the downstream batch.
- **Do not join by handle alone.** The `id` already includes the Telegram
  channel ID and message ID.
- **Do not reuse `sourceId` across platforms.** `tg:<channel>` is Telegram-only.
- **Media paths are local and may be absolute or relative to the tg-monitor
  working directory.** Configure the downstream media root accordingly; never
  serve them as public URLs.
- **Hash-only media** (`media: []`, `media_sha256` present) is not exportable as
  a normalized media entry; use `--media archive` for OCR handoff.
- **No answer-key compatibility** is implied by any of this.

## Media / OCR handoff

`media_manifest.jsonl` row:

```json
{
  "postId": "tg:100:7",
  "channelId": "tg:100",
  "mediaPath": "local/media/ent/7.jpg",
  "mediaSha256": "...",
  "postedAt": "2026-11-29T10:00:00Z",
  "text": "caption text"
}
```

An OCR worker should join its output back on `postId`, keep the media hash, and
attach OCR text as evidence for that post. `tg-monitor` does not call OCR.

## Alerts

`alerts.jsonl` carries `ruleId`, `severity`, `kind` (`rule`, `deleted`),
`messageId` and detail. A UI can show these without re-running rules. Rules live
in `tgmonitor/alerts.py`; override with `--rules`.

## Scheduling

- Windows Task Scheduler: run `python -m tgmonitor schedule --once --rescan 200`
  every 5 minutes.
- Long-running host: `python -m tgmonitor schedule --interval 300 --rescan 200`.
- Live events: run `python -m tgmonitor watch` as a service.
- `local/scheduler.lock` prevents duplicate workers.

## Operational order

```text
1. risk export (scores)          ← upstream risk workspace
2. tgmonitor ingest --db ...     ← gate + candidates
3. tgmonitor resolve --db ...    ← approved Telegram targets only
4. tgmonitor backfill ...        ← history
5. tgmonitor incremental/watch   ← ongoing
6. tgmonitor export --out ...    ← downstream batch
7. downstream analyzer/UI        ← its own contracts and run IDs
```

## Security and retention

- Keep `local/` private: it contains identifiers, messages and media.
- Do not commit `.env`, session files, DB, media or exports.
- Apply the unit’s retention policy to posts, media and alerts.
- A lead is not proof of guilt; the downstream system must preserve that label.
- Only public channels by default; private groups require explicit authorization
  and must not be auto-joined.
