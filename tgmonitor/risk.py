"""Risk manifest and score-export validation.

The service never recomputes risk. It stores supplied scores, selects the
latest version for gating, and keeps every version for audit.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .normalize import ENTITY_TYPES, PLATFORMS, ROLES

SCORE_COLUMNS = [
    "ack_no", "entity_id", "platform", "canonical", "raw_handle", "entity_type",
    "risk_score", "risk_band", "score_version", "scored_at", "scorer", "role",
    "platform_source", "platform_confidence", "confidence", "reasons", "complaint_ids",
]
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z$")
SCORE_RE = re.compile(r"^\d{1,3}(?:\.\d{1,2})?$")
ENTITY_ID_RE = re.compile(r"^[0-9a-f]{16}$")


class RiskContractError(ValueError):
    """The supplied risk export violates the agreed contract."""


@dataclass
class RiskScore:
    ack_no: str
    entity_id: str
    platform: str
    canonical: str
    raw_handle: str
    entity_type: str
    score: float
    risk_band: str
    score_version: str
    scored_at: str
    scorer: str
    role: str
    platform_source: str
    platform_confidence: str
    confidence: str
    reasons: str
    complaint_ids: str


@dataclass
class RiskBook:
    chosen: dict[tuple[str, str], RiskScore] = field(default_factory=dict)
    rows: list[RiskScore] = field(default_factory=list)

    def get(self, platform: str, canonical: str) -> RiskScore | None:
        return self.chosen.get((platform, canonical))


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RiskContractError(message)


def load_manifest(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    _require(isinstance(data, dict), "manifest must be an object")
    _require(data.get("export_version") == "risk-export/1", "manifest export_version must be risk-export/1")
    _require(data.get("level") == "entity", "manifest level must be entity")
    _require(data.get("scale") == "0-100", "manifest scale must be 0-100")
    _require(data.get("direction") == "higher_is_riskier", "manifest direction must be higher_is_riskier")
    _require(isinstance(data.get("scorer"), str) and data["scorer"], "manifest scorer is required")
    _require(isinstance(data.get("monitoring_eligibility"), bool), "monitoring_eligibility must be boolean")
    thresholds = data.get("thresholds")
    _require(isinstance(thresholds, dict), "manifest thresholds are required")
    for key in ("archive_below", "monitor_at_or_above", "priority_at_or_above"):
        _require(isinstance(thresholds.get(key), (int, float)), f"threshold {key} must be numeric")
    _require(
        thresholds["archive_below"] <= thresholds["monitor_at_or_above"] <= thresholds["priority_at_or_above"],
        "thresholds must be ordered archive <= monitor <= priority",
    )
    return data


def entity_id(platform: str, canonical: str) -> str:
    return hashlib.sha256(f"{platform}|{canonical}".encode("utf-8")).hexdigest()[:16]


def _parse_score(row: dict, line: int) -> RiskScore:
    def value(key: str) -> str:
        raw = row.get(key)
        return raw.strip() if isinstance(raw, str) else ""

    platform = value("platform")
    canonical = value("canonical")
    score_text = value("risk_score")
    _require(platform in PLATFORMS, f"line {line}: invalid platform")
    _require(canonical != "", f"line {line}: canonical is required")
    _require(score_text != "", f"line {line}: risk_score is required")
    _require(bool(SCORE_RE.match(score_text)), f"line {line}: risk_score format")
    score = float(score_text)
    _require(0 <= score <= 100, f"line {line}: risk_score out of range")
    _require(bool(TIMESTAMP_RE.match(value("scored_at"))), f"line {line}: scored_at must be UTC Z")
    try:
        datetime.fromisoformat(value("scored_at").replace("Z", "+00:00"))
    except ValueError as error:
        raise RiskContractError(f"line {line}: scored_at is not a real timestamp") from error
    _require(value("score_version") != "", f"line {line}: score_version is required")
    _require(value("entity_type") in ENTITY_TYPES, f"line {line}: invalid entity_type")
    _require(value("role") in ROLES, f"line {line}: invalid role")
    expected = entity_id(platform, canonical)
    _require(value("entity_id") == expected, f"line {line}: entity_id does not match platform|canonical")
    return RiskScore(
        ack_no=value("ack_no"), entity_id=value("entity_id"), platform=platform,
        canonical=canonical, raw_handle=value("raw_handle"),
        entity_type=value("entity_type"), score=score, risk_band=value("risk_band"),
        score_version=value("score_version"), scored_at=value("scored_at"),
        scorer=value("scorer"), role=value("role"),
        platform_source=value("platform_source"),
        platform_confidence=value("platform_confidence"),
        confidence=value("confidence"), reasons=value("reasons"),
        complaint_ids=value("complaint_ids"),
    )


def load_scores(path: str | Path) -> RiskBook:
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        _require(header == SCORE_COLUMNS, "risk score header must match the 17-column contract")
        rows = []
        seen: set[tuple[str, str]] = set()
        for line, row in enumerate(reader, start=2):
            score = _parse_score(row, line)
            key = (score.entity_id, score.score_version)
            _require(key not in seen, f"line {line}: duplicate entity_id + score_version")
            seen.add(key)
            rows.append(score)

    book = RiskBook(rows=rows)
    latest: dict[tuple[str, str], RiskScore] = {}
    for score in rows:
        key = (score.platform, score.canonical)
        current = latest.get(key)
        if current is None:
            latest[key] = score
            continue
        if current.scored_at == score.scored_at and current.score == score.score:
            if (current.role, current.entity_type, current.reasons) != (score.role, score.entity_type, score.reasons):
                raise RiskContractError(
                    "conflicting role/entity_type/reasons for an exact timestamp-and-score tie"
                )
        new_key = (datetime.fromisoformat(score.scored_at.replace("Z", "+00:00")), score.score)
        old_key = (datetime.fromisoformat(current.scored_at.replace("Z", "+00:00")), current.score)
        if new_key > old_key:
            latest[key] = score
    book.chosen = latest
    return book
