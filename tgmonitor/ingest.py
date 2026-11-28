"""M0 ingest: seed + risk export -> validated candidates and gate report."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from .gate import gate
from .normalize import Candidate, normalize_id_number
from .risk import load_manifest, load_scores
from . import db

SEED_COLUMNS = [
    "Acknowledgement No", "crime aditional information", "State", "District",
    "Police Station", "Id Number", "ID Name", "Category", "Sub Category",
    "Suspect Name", "Date",
]
COMPARE_COLUMNS = ["ack_no", "raw_handle", "platform", "match_status", "matched_entity_id", "reason"]


class IngestError(ValueError):
    pass


def _clean(value: str | None) -> str:
    return (value or "").strip()


def read_seed(path: str | Path) -> list[dict]:
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        if header != SEED_COLUMNS:
            raise IngestError("seed header does not match the expected 11 columns")
        return [row for row in reader]


def build_candidates(seed_rows: list[dict]) -> list[Candidate]:
    candidates: list[Candidate] = []
    for row in seed_rows:
        candidate = normalize_id_number(
            _clean(row.get("Id Number")),
            _clean(row.get("ID Name")),
            row.get("crime aditional information") or "",
        )
        candidate.ack_no = _clean(row.get("Acknowledgement No"))
        candidates.append(candidate)
    return candidates


def dedupe(candidates: list[Candidate]) -> tuple[list[Candidate], int]:
    seen: set[tuple] = set()
    unique: list[Candidate] = []
    for candidate in candidates:
        if candidate.parse_status == "parsed":
            key = (candidate.ack_no, candidate.platform, candidate.canonical)
        else:
            key = (candidate.ack_no, candidate.raw_handle)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique, len(candidates) - len(unique)


def _candidate_record(candidate: Candidate, score, status: str, reason: str) -> dict:
    return {
        "ack_no": candidate.ack_no,
        "raw_handle": candidate.raw_handle,
        "platform": candidate.platform,
        "canonical": candidate.canonical,
        "entity_type": candidate.entity_type,
        "platform_source": candidate.platform_source,
        "platform_confidence": candidate.platform_confidence,
        "parse_status": candidate.parse_status,
        "parse_reason": candidate.reason,
        "risk_score": score.score if score else None,
        "score_version": score.score_version if score else None,
        "scored_at": score.scored_at if score else None,
        "role": score.role if score else "unknown",
        "risk_band": score.risk_band if score else None,
        "reasons": score.reasons if score else None,
        "gate_status": status,
        "gate_reason": reason,
    }


def _compare(join_path: str | Path) -> dict:
    with open(join_path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        if header != COMPARE_COLUMNS:
            raise IngestError("join report header does not match the expected 6 columns")
        rows = list(reader)
    return {
        "rows": len(rows),
        "status": dict(Counter(row["match_status"] for row in rows)),
        "platform": dict(Counter(row["platform"] for row in rows)),
    }


def run(manifest_path: str | Path, scores_path: str | Path, seed_path: str | Path, out_dir: str | Path, compare_join: str | Path | None = None, db_path: str | Path | None = None) -> dict:
    manifest = load_manifest(manifest_path)
    book = load_scores(scores_path)
    seed_rows = read_seed(seed_path)
    candidates = build_candidates(seed_rows)
    raw_unique = len({(candidate.ack_no, candidate.raw_handle) for candidate in candidates})
    row_parse = Counter(candidate.parse_status for candidate in candidates)
    row_platform = Counter(candidate.platform for candidate in candidates)
    unique, _ = dedupe(candidates)

    records: list[dict] = []
    matched = 0
    for candidate in unique:
        score = book.get(candidate.platform, candidate.canonical) if candidate.parse_status == "parsed" else None
        if score is not None:
            matched += 1
        status, reason = gate(candidate, score, manifest)
        records.append(_candidate_record(candidate, score, status, reason))

    parse_counts = Counter(candidate.parse_status for candidate in unique)
    platform_counts = Counter(candidate.platform for candidate in unique)
    gate_counts = Counter(record["gate_status"] for record in records)
    gate_reasons = Counter(record["gate_reason"] for record in records)
    matched_platforms = Counter(
        record["platform"] for record in records if record["risk_score"] is not None
    )

    report = {
        "version": "m0/1",
        "manifest": {
            "export_version": manifest["export_version"],
            "scorer": manifest["scorer"],
            "scale": manifest["scale"],
            "direction": manifest["direction"],
            "monitoring_eligibility": manifest["monitoring_eligibility"],
            "thresholds": manifest["thresholds"],
            "threshold_status": manifest.get("threshold_status"),
        },
        "seed": {
            "rows": len(seed_rows),
            "raw_unique_pairs": raw_unique,
            "unique_links": len(unique),
            "duplicate_rows": len(seed_rows) - raw_unique,
            "canonical_merges": raw_unique - len(unique),
            "row_parse": dict(row_parse),
            "row_platform": dict(row_platform),
        },
        "parse": dict(parse_counts),
        "platform": dict(platform_counts),
        "risk": {
            "rows": len(book.rows),
            "matched_candidates": matched,
            "matched_platform": dict(matched_platforms),
        },
        "gate": dict(gate_counts),
        "gate_reason": dict(gate_reasons),
    }
    if compare_join is not None:
        report["compare_join"] = _compare(compare_join)
    if db_path is not None:
        connection = db.connect(db_path)
        db.import_candidates(connection, records)
        report["db"] = db.counts(connection)
        connection.close()

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "candidates.jsonl"
    with open(records_path, "w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    (out / "aggregate.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report
