"""Input validation shared by the web UI, the CLI and the configuration loader.

Every function either returns a cleaned value or raises
:class:`ValidationError` with a message that tells the user how to fix it.
"""

from __future__ import annotations

import os
import re

MIN_MEMORY_MB = 128
MAX_DISK_GB = 2048
MAX_CPUS_CAP = 64

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?\s*$", re.IGNORECASE)
# Docker image reference: [registry[:port]/]name[/name...][:tag][@digest]
_COMPONENT = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE_RE = re.compile(
    rf"^(?:[a-zA-Z0-9.-]+(?::\d+)?/)?{_COMPONENT}(?:/{_COMPONENT})*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$"
)
_CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SEARCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,127}$")


class ValidationError(ValueError):
    """Raised when user input is invalid. The message is shown to the user."""


def host_cpu_count() -> int:
    return os.cpu_count() or 1


def host_memory_mb() -> int:
    """Total physical memory in MB (falls back to 64 GB when unknown)."""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    try:  # macOS / other POSIX
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        return pages * size // (1024 * 1024)
    except (ValueError, OSError, AttributeError):
        return 64 * 1024


def _to_int(value, field: str) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be a whole number.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    raise ValidationError(f"{field} must be a whole number, got '{value}'.")


def parse_size(value, unit: str, field: str) -> int:
    """Parse sizes such as ``2048``, ``"2G"``, ``"512M"`` or ``"20GB"``.

    Plain numbers are interpreted in ``unit`` ("M" or "G"). Returns an integer
    in ``unit``.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number, suffix = float(value), ""
    elif isinstance(value, str) and (m := _SIZE_RE.match(value)):
        number, suffix = float(m.group(1)), m.group(2).upper()
    else:
        raise ValidationError(f"{field} must be a size like 2048, 2G or 512M, got '{value}'.")
    factors = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024 * 1024}
    in_mb = number * factors[suffix or unit.upper()]
    result = in_mb if unit.upper() == "M" else in_mb / 1024
    if result != int(result):
        raise ValidationError(f"{field} must be a whole number of {unit.upper()}B, got '{value}'.")
    return int(result)


def validate_name(value, field: str = "Name") -> str:
    name = str(value or "").strip()
    if not name:
        raise ValidationError(f"{field} is required.")
    if not _NAME_RE.match(name):
        raise ValidationError(
            f"{field} '{name}' is not valid. Use letters, digits, '.', '_' or '-', "
            "start with a letter or digit, and keep it under 64 characters."
        )
    return name


def validate_cpus(value) -> int:
    cpus = _to_int(value, "CPU count")
    limit = min(host_cpu_count(), MAX_CPUS_CAP)
    if cpus < 1:
        raise ValidationError("CPU count must be at least 1.")
    if cpus > limit:
        raise ValidationError(f"CPU count {cpus} is more than this host has ({limit}).")
    return cpus


def validate_memory(value) -> int:
    """Return memory in MB."""
    mb = parse_size(value, "M", "Memory")
    limit = host_memory_mb()
    if mb < MIN_MEMORY_MB:
        raise ValidationError(f"Memory must be at least {MIN_MEMORY_MB} MB.")
    if mb > limit:
        raise ValidationError(f"Memory {mb} MB is more than this host has ({limit} MB).")
    return mb


def validate_disk(value) -> int:
    """Return disk size in GB."""
    gb = parse_size(value, "G", "Disk size")
    if gb < 1:
        raise ValidationError("Disk size must be at least 1 GB.")
    if gb > MAX_DISK_GB:
        raise ValidationError(f"Disk size must be at most {MAX_DISK_GB} GB.")
    return gb


def validate_image_ref(value, field: str = "Image name") -> str:
    ref = str(value or "").strip()
    if not ref:
        raise ValidationError(f"{field} is required.")
    if not _IMAGE_RE.match(ref):
        raise ValidationError(
            f"{field} '{ref}' is not a valid Docker reference. Use lowercase, e.g. "
            "'myapp', 'myapp:1.0' or 'user/myapp:latest'."
        )
    return ref


def validate_container_ref(value) -> str:
    ref = str(value or "").strip()
    if not ref:
        raise ValidationError("Container ID or name is required.")
    if not _CONTAINER_RE.match(ref):
        raise ValidationError(f"'{ref}' is not a valid container ID or name.")
    return ref


def validate_search_term(value) -> str:
    term = str(value or "").strip()
    if not term:
        raise ValidationError("Enter a name to search for.")
    if not _SEARCH_RE.match(term):
        raise ValidationError(f"'{term}' contains characters that cannot appear in an image name.")
    return term


def validate_path(value, field: str = "Path") -> str:
    path = str(value or "").strip()
    if not path:
        raise ValidationError(f"{field} is required.")
    if "\x00" in path:
        raise ValidationError(f"{field} contains an invalid character.")
    return os.path.abspath(os.path.expanduser(path))
