"""Conservative normalization of seed `Id Number` values.

Mirrors docs/risk-monitoring/normalization.md: exact platform + canonical
matches only, no fuzzy joins, no cross-platform handle reuse.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

PLATFORMS = (
    "telegram", "instagram", "facebook", "x", "youtube", "sharechat",
    "phone", "upi", "unknown",
)
ENTITY_TYPES = ("channel", "group", "user", "profile", "identifier", "unknown")
ROLES = ("accused", "suspect", "victim", "complainant", "witness", "informant", "unknown")

HOST_PLATFORM = {
    "t.me": "telegram",
    "telegram.me": "telegram",
    "instagram.com": "instagram",
    "facebook.com": "facebook",
    "youtube.com": "youtube",
    "x.com": "x",
    "twitter.com": "x",
    "sharechat.com": "sharechat",
}

USERNAME_PATTERNS = {
    "telegram": re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$"),
    "instagram": re.compile(r"^[A-Za-z0-9._]{1,30}$"),
    "facebook": re.compile(r"^[A-Za-z0-9.]{5,50}$"),
    "x": re.compile(r"^[A-Za-z0-9_]{1,15}$"),
    "youtube": re.compile(r"^@[A-Za-z0-9._-]{3,30}$"),
    "sharechat": re.compile(r"^[A-Za-z0-9_-]{3,50}$"),
}

CANONICAL_PREFIX = {
    "telegram": "t.me/",
    "instagram": "instagram.com/",
    "facebook": "facebook.com/",
    "x": "x.com/",
    "youtube": "youtube.com/",
    "sharechat": "sharechat.com/",
}

UPI_SUFFIXES = {
    "okhdfcbank", "okicici", "okaxis", "oksbi", "ybl", "paytm", "apl",
    "ibl", "axl", "upi", "airtel", "freecharge", "jio", "icici",
}

PLATFORM_WORDS = {
    "telegram": ("telegram", "t.me", "tg"),
    "instagram": ("instagram", "insta", "ig"),
    "facebook": ("facebook", "fb"),
    "youtube": ("youtube", "yt"),
    "x": ("twitter", "x.com"),
    "sharechat": ("sharechat",),
}

HANDLE_RE = re.compile(r"^@[A-Za-z][A-Za-z0-9_.]{3,31}$")
PHONE_RE = re.compile(r"^(?:\+91)?[6-9]\d{9}$")
UPI_RE = re.compile(r"^[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9.-]{1,}$")


@dataclass
class Candidate:
    ack_no: str
    raw_handle: str
    platform: str = "unknown"
    canonical: str = ""
    entity_type: str = "unknown"
    platform_source: str = "assumed"
    platform_confidence: str = "low"
    parse_status: str = "unsupported_format"
    reason: str = "invalid_or_unsupported_id_format"


def _unsupported(raw: str, reason: str = "invalid_or_unsupported_id_format", platform: str = "unknown") -> Candidate:
    return Candidate(
        ack_no="", raw_handle=raw, platform=platform,
        parse_status="unsupported_format", reason=reason,
    )


def _narrative_platform(handle: str, narrative: str) -> str | None:
    """Exactly one platform word within 80 chars of the handle, else None."""
    if not narrative:
        return None
    lower = narrative.lower()
    needle = handle.lower()
    index = lower.find(needle)
    if index < 0:
        return None
    window = lower[max(0, index - 80) : index + len(needle) + 80]
    hits: list[str] = []
    for platform, words in PLATFORM_WORDS.items():
        for word in words:
            pattern = r"(?<![\w.])" + re.escape(word) + r"(?![\w])"
            if re.search(pattern, window):
                hits.append(platform)
                break
    hits = sorted(set(hits))
    return hits[0] if len(hits) == 1 else None


def _infer_from_id_name(id_name: str) -> str | None:
    lower = (id_name or "").lower()
    for platform, words in PLATFORM_WORDS.items():
        for word in words:
            if re.search(r"(?<![\w.])" + re.escape(word) + r"(?![\w])", lower):
                return platform
    return None


RESERVED_PATHS = {
    "instagram": {"p", "reel", "reels", "stories", "tv", "explore", "accounts", "direct"},
    "facebook": {"share", "profile.php", "watch", "groups", "events", "marketplace", "login"},
    "x": {"i", "status", "home", "search", "explore", "settings"},
    "telegram": {"c", "s", "joinchat"},
    "sharechat": set(),
}
QUERY_PROFILE_PLATFORMS = {"instagram", "facebook", "x", "youtube"}


def _parse_url(raw: str) -> Candidate | None:
    text = raw.strip()
    if not re.match(
        r"^(?:https?://)?(?:www\.)?"
        r"(?:t\.me|telegram\.me|instagram\.com|facebook\.com|youtube\.com|x\.com|twitter\.com|sharechat\.com)"
        r"(?:/|$)",
        text,
        re.IGNORECASE,
    ):
        return None
    candidate = text if "://" in text else "https://" + text
    parts = urlsplit(candidate)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    platform = HOST_PLATFORM.get(host)
    if parts.scheme not in ("http", "https"):
        return _unsupported(raw, "unsupported_url_scheme", platform or "unknown")
    if platform is None:
        return _unsupported(raw, "unsupported_host")
    if parts.fragment or parts.username or parts.password or parts.port:
        return _unsupported(raw, "url_has_query_fragment_or_userinfo", platform)

    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        return _unsupported(raw, "url_missing_username", platform)

    if platform == "telegram":
        if parts.query:
            return _unsupported(raw, "telegram_query_not_allowed", platform)
        if len(segments) == 1:
            username = segments[0]
        elif len(segments) == 2 and segments[1].isdigit() and USERNAME_PATTERNS["telegram"].match(segments[0]):
            username = segments[0]
        else:
            return _unsupported(raw, "url_not_single_path_segment", platform)
        if username.startswith("+") or username.lower() in RESERVED_PATHS["telegram"]:
            return _unsupported(raw, "telegram_invite_or_private_path", platform)
    else:
        if len(segments) != 1:
            return _unsupported(raw, "url_not_single_path_segment", platform)
        username = segments[0]
        if parts.query and platform not in QUERY_PROFILE_PLATFORMS:
            return _unsupported(raw, "url_has_query_fragment_or_userinfo", platform)
        if username.lower() in RESERVED_PATHS.get(platform, set()):
            return _unsupported(raw, "reserved_content_path", platform)

    pattern = USERNAME_PATTERNS[platform]
    if not pattern.match(username):
        return _unsupported(raw, "invalid_username", platform)
    canonical = CANONICAL_PREFIX[platform] + username.lower()
    entity_type = "profile" if platform != "telegram" else "unknown"
    return Candidate(
        ack_no="", raw_handle=raw, platform=platform, canonical=canonical,
        entity_type=entity_type, platform_source="url", platform_confidence="high",
        parse_status="parsed", reason="parsed_from_url",
    )


def normalize_id_number(raw: str, id_name: str = "", narrative: str = "") -> Candidate:
    """Return one conservative candidate for a seed `Id Number` value."""
    text = (raw or "").strip()
    if not text:
        return _unsupported(raw, "empty_value")

    url_candidate = _parse_url(text)
    if url_candidate is not None:
        return url_candidate

    compact = re.sub(r"[\s-]", "", text)
    if PHONE_RE.match(compact):
        digits = compact.lstrip("+")
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        return Candidate(
            ack_no="", raw_handle=raw, platform="phone", canonical=digits,
            entity_type="identifier", platform_source="inferred",
            platform_confidence="high", parse_status="parsed", reason="parsed_phone",
        )

    if UPI_RE.match(text):
        suffix = text.rsplit("@", 1)[1].lower()
        if suffix in UPI_SUFFIXES:
            return Candidate(
                ack_no="", raw_handle=raw, platform="upi", canonical=text.lower(),
                entity_type="identifier", platform_source="inferred",
                platform_confidence="high", parse_status="parsed", reason="parsed_upi",
            )
        return _unsupported(raw, "unsupported_upi_suffix")

    if HANDLE_RE.match(text):
        platform = _infer_from_id_name(id_name)
        source = "inferred"
        confidence = "low"
        if platform is None:
            platform = _narrative_platform(text, narrative)
            source = "narrative"
            confidence = "medium"
        if platform is None:
            return Candidate(
                ack_no="", raw_handle=raw, platform="unknown", canonical="",
                entity_type="unknown", platform_source="assumed",
                platform_confidence="low", parse_status="ambiguous_platform",
                reason="platform_not_established",
            )
        canonical = CANONICAL_PREFIX[platform] + text.lstrip("@").lower()
        entity_type = "profile" if platform != "telegram" else "unknown"
        return Candidate(
            ack_no="", raw_handle=raw, platform=platform, canonical=canonical,
            entity_type=entity_type, platform_source=source,
            platform_confidence=confidence, parse_status="parsed",
            reason="parsed_handle",
        )

    if "@" in text:
        if text.startswith("@"):
            return _unsupported(raw, "invalid_handle")
        return Candidate(
            ack_no="", raw_handle=raw, platform="unknown", canonical="",
            entity_type="unknown", platform_source="assumed",
            platform_confidence="low", parse_status="ambiguous_platform",
            reason="platform_not_established",
        )

    return _unsupported(raw, "invalid_or_unsupported_id_format")
