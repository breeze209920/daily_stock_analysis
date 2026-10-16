"""Stable machine identity used by the licensing activation flow."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import sys
import uuid
from functools import lru_cache

DEVICE_MACHINE_CODE_HEADER = "X-Device-Machine-Code"


def normalize_machine_code(value: object) -> str:
    """Normalize a client-supplied device code without accepting path-like input."""
    text = str(value or "").strip().upper()
    if not text or len(text) < 8 or len(text) > 256:
        return ""
    if not re.fullmatch(r"[A-Z0-9-]+", text):
        return ""
    return text


def resolve_request_machine_code(request=None, provided: object = "") -> str:
    """Return the device code that identifies the machine serving this request.

    Licensing is bound to the host, so the identity used for entitlement checks
    is always derived from this machine. A caller-supplied value - the session
    ``machine`` claim or the ``X-Device-Machine-Code`` header - is only a hint
    and is deliberately ignored: any client could otherwise claim to be every
    licensed device and reuse one seat from any host.

    ``request`` and ``provided`` are retained so existing call sites keep
    working; neither changes the result.
    """
    del request, provided
    return get_machine_code()


def _windows_machine_guid() -> str:
    try:
        import winreg
    except ImportError:
        return ""

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as key:
            value, _value_type = winreg.QueryValueEx(key, "MachineGuid")
            return str(value or "").strip()
    except OSError:
        return ""


@lru_cache(maxsize=1)
def get_machine_code() -> str:
    """Return a stable, non-secret machine identifier for license activation."""
    components = [
        platform.node(),
        platform.machine(),
        platform.system(),
        _windows_machine_guid(),
        f"{uuid.getnode():012x}",
    ]
    digest = hashlib.sha256("|".join(components).encode("utf-8")).hexdigest().upper()
    groups = [digest[index:index + 6] for index in range(0, 36, 6)]
    return "STOCK-" + "-".join(groups)


@lru_cache(maxsize=1)
def get_device_info() -> dict[str, str | int | None]:
    """Return display-safe device details for the authorization panel."""
    return {
        "hostname": platform.node() or "",
        "os_name": platform.system() or "",
        "os_version": platform.release() or "",
        "architecture": platform.machine() or "",
        "processor": platform.processor() or "",
        "logical_cores": os.cpu_count(),
        "python_version": platform.python_version() or sys.version.split()[0],
    }
