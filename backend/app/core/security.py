"""Security validators, allowlists, path confinement, and resource checks."""

import ipaddress
from pathlib import Path
import re
import secrets
import shutil
import socket
from typing import Optional
from urllib.parse import urlparse


class SecurityValidationError(ValueError):
    """Raised when user-supplied input fails security validation."""


class InsufficientDiskSpaceError(RuntimeError):
    """Raised when free disk space is below the configured threshold."""


class StorageQuotaExceededError(InsufficientDiskSpaceError):
    """Raised when managed storage usage exceeds the configured quota."""


ALLOWED_VIDEO_CONTAINERS = frozenset({"mp4", "mkv", "webm"})
ALLOWED_AUDIO_CONTAINERS = frozenset({"mp3", "m4a", "opus", "flac", "wav"})
ALLOWED_QUALITIES = frozenset(
    {"best", "2160p", "1440p", "1080p", "720p", "480p", "360p", "audio_best"}
)
ALLOWED_AUDIO_BITRATES = frozenset({"128", "192", "256", "320"})

FORMAT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
ENTITY_ID_PATTERN = re.compile(r"^[a-f0-9]{16,64}$")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*]+')
_WHITESPACE_RE = re.compile(r"\s+")
_DISALLOWED_HOST_SUFFIXES = (".localhost", ".local", ".internal")


def generate_entity_id() -> str:
    """Generate a non-predictable 32-char hexadecimal identifier."""
    return secrets.token_hex(16)


def validate_entity_id(entity_id: str) -> str:
    """Validate that an entity identifier matches the expected hex format."""
    if not isinstance(entity_id, str) or not ENTITY_ID_PATTERN.fullmatch(entity_id):
        raise SecurityValidationError("Invalid identifier format.")
    return entity_id


def _parse_ip(
    ip_str: str,
) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse an IP literal or return None when the input is a domain name."""
    try:
        return ipaddress.ip_address(ip_str)
    except ValueError:
        return None


def _is_disallowed_ip_obj(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Check disallowed address flags on an ipaddress object (including IPv4-mapped)."""
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None and _is_disallowed_ip_flags(mapped):
        return True
    return _is_disallowed_ip_flags(ip_obj)


def _is_disallowed_ip_flags(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return True if the IP belongs to loopback, private, link-local, or reserved ranges."""
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_media_url(
    url: str,
    *,
    allow_private: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate and normalize an external HTTP(S) media URL."""
    if not isinstance(url, str):
        raise SecurityValidationError("URL must be a string.")

    normalized = url.strip()
    if not normalized:
        raise SecurityValidationError("URL must not be empty.")
    if len(normalized) > 2048:
        raise SecurityValidationError("URL exceeds maximum allowed length (2048).")
    if normalized.startswith("-"):
        raise SecurityValidationError("URL must not start with '-'.")
    if _CONTROL_CHARS_RE.search(normalized):
        raise SecurityValidationError("URL contains disallowed control characters.")

    parsed = urlparse(normalized)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SecurityValidationError("Only http and https URLs are supported.")

    if parsed.username is not None or parsed.password is not None:
        raise SecurityValidationError("URLs containing embedded credentials are not allowed.")

    hostname = parsed.hostname
    if not hostname:
        raise SecurityValidationError("URL must contain a valid hostname.")

    host_lower = hostname.lower().rstrip(".")
    if not allow_private:
        if host_lower == "localhost" or host_lower.endswith(_DISALLOWED_HOST_SUFFIXES):
            raise SecurityValidationError("Private or local network URLs are not allowed.")

        literal_ip = _parse_ip(host_lower)
        if literal_ip is not None:
            if _is_disallowed_ip_obj(literal_ip):
                raise SecurityValidationError(
                    "Private or local network URLs are not allowed."
                )
        elif resolve_dns:
            # Hostname is not a literal IP address; check DNS resolution when enabled.
            try:
                addr_infos = socket.getaddrinfo(host_lower, None)
            except OSError:
                addr_infos = []
            for info in addr_infos:
                sockaddr = info[4]
                if not sockaddr:
                    continue
                resolved_str = str(sockaddr[0]).split("%", 1)[0]
                resolved_ip = _parse_ip(resolved_str)
                if resolved_ip is not None and _is_disallowed_ip_obj(resolved_ip):
                    raise SecurityValidationError(
                        "Private or local network URLs are not allowed."
                    )

    return normalized


def validate_format_id(format_id: Optional[str]) -> Optional[str]:
    """Validate an optional yt-dlp format selector token."""
    if format_id is None:
        return None
    if not isinstance(format_id, str):
        raise SecurityValidationError("Format ID must be a string.")
    cleaned = format_id.strip()
    if not cleaned:
        return None
    if cleaned.startswith("-") or ".." in cleaned:
        raise SecurityValidationError("Format ID contains disallowed sequence.")
    if not FORMAT_ID_PATTERN.fullmatch(cleaned):
        raise SecurityValidationError("Format ID contains invalid characters.")
    return cleaned


def validate_container_for_media_type(
    media_type: str, container: Optional[str]
) -> Optional[str]:
    """Validate that an optional output container is allowed for the media type."""
    if container is None:
        return None
    normalized = container.strip().lower()
    if media_type == "video":
        if normalized not in ALLOWED_VIDEO_CONTAINERS:
            raise SecurityValidationError(
                f"Container '{container}' is not allowed for video downloads."
            )
    elif media_type == "audio":
        if normalized not in ALLOWED_AUDIO_CONTAINERS:
            raise SecurityValidationError(
                f"Container '{container}' is not allowed for audio downloads."
            )
    else:
        raise SecurityValidationError(f"Unsupported media type '{media_type}'.")
    return normalized


def sanitize_filename(name: str, fallback: str = "media") -> str:
    """Sanitize a media title into a safe cross-platform filename stem."""
    if not isinstance(name, str):
        return fallback

    cleaned = _CONTROL_CHARS_RE.sub("", name)
    cleaned = cleaned.replace("..", "_")
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    if len(cleaned) > 140:
        cleaned = cleaned[:140].rstrip(" .")
    if not cleaned or set(cleaned) <= {"_", " "}:
        return fallback
    return cleaned


def ensure_path_within_directory(path: Path, base_dir: Path) -> Path:
    """Ensure that a target path resolves strictly inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_path = path.resolve()
    if resolved_path == resolved_base or not resolved_path.is_relative_to(resolved_base):
        raise SecurityValidationError("Resolved path escapes allowed directory.")
    return resolved_path


def check_free_disk_space(target_dir: Path, min_free_mb: int) -> int:
    """Verify sufficient free disk space is available at target_dir."""
    probe_dir = target_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent

    usage = shutil.disk_usage(probe_dir)
    if min_free_mb <= 0:
        return usage.free

    required_bytes = min_free_mb * 1024 * 1024
    if usage.free < required_bytes:
        free_mb = usage.free // (1024 * 1024)
        raise InsufficientDiskSpaceError(
            f"Insufficient free disk space: {free_mb} MB available, {min_free_mb} MB required."
        )
    return usage.free
