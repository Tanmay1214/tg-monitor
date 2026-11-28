"""Admission gate. Risk is supplied; this module only classifies candidates."""

from __future__ import annotations

from .normalize import Candidate
from .risk import RiskScore

BLOCKED_ROLES = {"victim", "complainant", "witness", "informant"}
ELIGIBLE_ROLES = {"accused", "suspect"}


def gate(candidate: Candidate, score: RiskScore | None, manifest: dict) -> tuple[str, str]:
    """Return (gate_status, reason). Never invents a score."""
    if candidate.parse_status == "ambiguous_platform":
        return "ambiguous_platform", "platform_not_established"
    if candidate.parse_status == "unsupported_format":
        return "unsupported_format", candidate.reason
    if score is None:
        return "unscored", "no_matching_entity_score"

    if score.role in BLOCKED_ROLES:
        return "blocked_role", f"role_{score.role}"
    if candidate.platform != "telegram":
        return "unsupported_platform", f"platform_{candidate.platform}"

    thresholds = manifest["thresholds"]
    if score.score < thresholds["archive_below"]:
        return "archived", "score_below_archive_threshold"

    if not manifest["monitoring_eligibility"]:
        if score.score >= thresholds["monitor_at_or_above"]:
            return "blocked_eligibility", "monitoring_eligibility_false"
        return "review", "score_in_review_band"

    if score.role not in ELIGIBLE_ROLES:
        return "review", "role_requires_review"
    if score.score >= thresholds["priority_at_or_above"]:
        return "priority_candidate", "score_at_or_above_priority"
    if score.score >= thresholds["monitor_at_or_above"]:
        return "monitor_candidate", "score_at_or_above_monitor"
    return "review", "score_in_review_band"
