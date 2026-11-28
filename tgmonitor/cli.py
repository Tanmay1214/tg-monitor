"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .alerts import AlertRuleError, load_rules
from .config import ConfigError, load_settings
from .ingest import IngestError, run
from .risk import RiskContractError


def _media_args(parser) -> None:
    parser.add_argument("--media", choices=("none", "hash", "archive"), default="none")
    parser.add_argument("--media-root", default="local/media")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tgmonitor")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="validate seed + risk export and build the gate report")
    ingest.add_argument("--manifest", required=True)
    ingest.add_argument("--scores", required=True)
    ingest.add_argument("--seed", required=True)
    ingest.add_argument("--out", required=True)
    ingest.add_argument("--db", default=None, help="optional SQLite path to import candidates")
    ingest.add_argument("--compare-join", default=None, help="optional producer join report for parity counts")

    auth = commands.add_parser("auth", help="Telegram session management")
    auth.add_argument("action", choices=("login", "status", "logout"))

    lookup = commands.add_parser("lookup", help="resolve one Telegram target for a smoke check")
    lookup.add_argument("target", help="@username, t.me link, or numeric id")

    resolve = commands.add_parser("resolve", help="resolve approved Telegram candidates from SQLite")
    resolve.add_argument("--db", required=True)

    backfill = commands.add_parser("backfill", help="backfill messages for resolved channels")
    backfill.add_argument("--db", required=True)
    backfill.add_argument("--limit", type=int, default=None)
    _media_args(backfill)

    incremental = commands.add_parser("incremental", help="fetch new messages and rescan recent posts")
    incremental.add_argument("--db", required=True)
    incremental.add_argument("--limit", type=int, default=None)
    incremental.add_argument("--rescan", type=int, default=0)
    incremental.add_argument("--rules", default=None)
    _media_args(incremental)

    watch = commands.add_parser("watch", help="live new/edit/delete events for resolved channels")
    watch.add_argument("--db", required=True)
    watch.add_argument("--rules", default=None)
    _media_args(watch)

    export = commands.add_parser("export", help="write JSONL exports for downstream analysis")
    export.add_argument("--db", required=True)
    export.add_argument("--out", required=True)

    schedule = commands.add_parser("schedule", help="run incremental sync on an interval")
    schedule.add_argument("--db", required=True)
    schedule.add_argument("--interval", type=int, default=300)
    schedule.add_argument("--rescan", type=int, default=200)
    schedule.add_argument("--rules", default=None)
    schedule.add_argument("--once", action="store_true")
    _media_args(schedule)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "ingest":
        try:
            report = run(args.manifest, args.scores, args.seed, args.out, args.compare_join, args.db)
        except (RiskContractError, IngestError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        except (OSError, json.JSONDecodeError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if args.command == "export":
        from .export import export
        try:
            result = export(args.db, args.out)
        except OSError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    try:
        rules = load_rules(args.rules) if getattr(args, "rules", None) else load_rules()
    except (AlertRuleError, json.JSONDecodeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    try:
        settings = load_settings()
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    from . import auth

    try:
        if args.command == "auth":
            if args.action == "login":
                result = asyncio.run(auth.login(settings))
            elif args.action == "status":
                result = asyncio.run(auth.status(settings))
            else:
                result = asyncio.run(auth.logout(settings))
        elif args.command == "lookup":
            result = asyncio.run(auth.resolve(settings, args.target))
        elif args.command in ("resolve", "backfill", "incremental", "watch", "schedule"):
            from .client import create_client
            from . import scheduler, sync
            client = create_client(settings)
            if args.command == "resolve":
                result = asyncio.run(sync.resolve_candidates(client, args.db))
            elif args.command == "backfill":
                result = asyncio.run(
                    sync.backfill(client, args.db, args.limit, args.media, args.media_root)
                )
            elif args.command == "incremental":
                result = asyncio.run(
                    sync.incremental(
                        client, args.db, args.limit, args.media, args.rescan,
                        args.media_root, rules,
                    )
                )
            elif args.command == "watch":
                asyncio.run(sync.watch(client, args.db, args.media, args.media_root, rules))
                result = {"status": "watch_stopped"}
            else:
                result = asyncio.run(
                    scheduler.run(
                        settings, args.db, args.interval, args.rescan,
                        args.media, args.media_root, args.once,
                    )
                )
        else:
            print("error: unknown command", file=sys.stderr)
            return 2
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception as error:  # noqa: BLE001 - no tracebacks for session errors
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
