"""Small helpers for keeping credentials out of evidence and diagnostics."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

_SENSITIVE_KEY = re.compile(
    r"(?:api[-_]?key|access[-_]?token|auth(?:orization)?|password|passwd|secret|"
    r"signature|credential|client[-_]?secret|cookie|(?:^|[-_])token(?:$|[-_])|"
    r"(?:^|[-_])key(?:$|[-_]))", re.I,
)
_BEARER = re.compile(r"^\s*Bearer\s+(.+?)\s*$", re.I)
REDACTED = "[REDACTED]"


def credential_values(config=None):
    """Return known secret values from an adapter configuration."""
    config = config or {}
    values = set()
    for key, value in (config.get("headers") or {}).items():
        text = str(value or "").strip()
        if not text:
            continue
        values.add(text)
        match = _BEARER.match(text)
        if match:
            values.add(match.group(1))
        if _SENSITIVE_KEY.search(str(key)):
            values.add(text)
    if config.get("api_key"):
        values.add(str(config["api_key"]))
    raw_url = str(config.get("base_url") or "")
    try:
        parsed = urlsplit(raw_url)
        if parsed.username:
            values.add(parsed.username)
        if parsed.password:
            values.add(parsed.password)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False):
            if _SENSITIVE_KEY.search(key) and value:
                values.add(value)
    except ValueError:
        pass
    return tuple(sorted((v for v in values if len(v) >= 4), key=len, reverse=True))


def redact(value, secrets=()):
    """Recursively redact sensitive fields and known credentials in strings."""
    secrets = tuple(sorted((str(secret) for secret in secrets if secret and len(str(secret)) >= 4),
                           key=len, reverse=True))
    if isinstance(value, dict):
        return {key: (REDACTED if _SENSITIVE_KEY.search(str(key)) and item not in (None, "", [], {})
                      else redact(item, secrets)) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, tuple):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        result = value
        for secret in secrets:
            result = result.replace(secret, REDACTED)
        return result
    return value


def validate_target_url(value):
    """Reject target URLs that can leak credentials through configuration or logs."""
    raw = str(value or "").strip()
    try:
        parsed = urlsplit(raw)
        valid = parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        valid = False
        parsed = None
    if not valid:
        raise ValueError("接口地址须为有效的 HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("接口地址不能包含用户名或密码；请将凭据配置在请求头中")
    if parsed.query or parsed.fragment:
        raise ValueError("接口地址不能包含查询参数或片段；请将凭据配置在请求头中")
    return raw.rstrip("/")


def same_origin(first, second):
    """Compare HTTP(S) origins using normalized scheme, hostname, and port."""
    try:
        left = urlsplit(str(first or "").strip())
        right = urlsplit(str(second or "").strip())
        left_scheme = left.scheme.lower()
        right_scheme = right.scheme.lower()
        if left_scheme not in ("http", "https") or right_scheme not in ("http", "https"):
            return False
        left_port = left.port if left.port is not None else (443 if left_scheme == "https" else 80)
        right_port = right.port if right.port is not None else (443 if right_scheme == "https" else 80)
        return (
            left_scheme == right_scheme
            and (left.hostname or "").lower() == (right.hostname or "").lower()
            and left_port == right_port
        )
    except ValueError:
        return False


def validate_target_path(value):
    """Keep target routes relative and free of query-string credentials."""
    raw = str(value or "/").strip()
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("接口路径只能包含相对路径，查询参数请改用请求头配置")
    return "/" + raw.lstrip("/")
