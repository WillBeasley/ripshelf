"""What a machine running ripshelf says about itself, for Settings → Workers.

A worker sends this with its registration and every heartbeat, and the controller
reads its own. Only the standard library: /proc on Linux, which is cheap enough to
read every few seconds, and whatever else Python offers elsewhere. A value that can't
be read is left out (the page shows it as unknown), so nothing here ever fails.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import socket
import sys
import time
from pathlib import Path

from .. import __version__


def _os_name() -> str:
    """The distribution's name (in a container, the image's), else the system and release."""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return f"{platform.system()} {platform.release()}".strip()


def _memory() -> tuple[int | None, int | None]:
    """Total and available memory in bytes."""
    if sys.platform == "win32":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("available", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                        ("page_available", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                        ("virtual_available", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]
        st = Status(length=ctypes.sizeof(Status))
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
                return st.total, st.available
        except (AttributeError, OSError):
            pass
        return None, None
    try:
        fields = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, _, rest = line.partition(":")
            fields[key] = int(rest.split()[0]) * 1024
        return fields.get("MemTotal"), fields.get("MemAvailable", fields.get("MemFree"))
    except (OSError, ValueError, IndexError):
        return None, None


class CpuMeter:
    """How busy the CPUs were since the last reading, as a percentage (Linux only).

    The first reading has nothing to compare with, so it's None."""

    def __init__(self, stat: Path = Path("/proc/stat")) -> None:
        self.stat = stat
        self._last: tuple[int, int] | None = None

    def _read(self) -> tuple[int, int] | None:
        try:
            with self.stat.open(encoding="ascii") as f:
                parts = f.readline().split()
        except OSError:
            return None
        if not parts or parts[0] != "cpu":
            return None
        ticks = [int(x) for x in parts[1:]]
        idle = ticks[3] + (ticks[4] if len(ticks) > 4 else 0)  # idle and iowait
        return sum(ticks), idle

    def percent(self) -> float | None:
        now = self._read()
        last, self._last = self._last, now
        if now is None or last is None or now[0] <= last[0]:
            return None
        busy = 1 - (now[1] - last[1]) / (now[0] - last[0])
        return round(max(0.0, min(1.0, busy)) * 100, 1)


def host_info(scratch: Path | str | None, cpu: CpuMeter | None = None) -> dict:
    """This machine, as a worker reports it (see models.WorkerHost)."""
    out: dict = {"version": __version__, "hostname": socket.gethostname(), "os": _os_name(),
                 "cpu_count": os.cpu_count()}
    try:
        out["load_1m"] = round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):  # not on Windows
        pass
    if cpu is not None and (pct := cpu.percent()) is not None:
        out["cpu_percent"] = pct
    total, available = _memory()
    if total:
        out["memory_total"], out["memory_available"] = total, available
    if scratch:
        try:
            du = shutil.disk_usage(scratch)
            out["scratch_free"], out["scratch_total"] = du.free, du.total
        except OSError:
            pass
    out["started_at"] = _STARTED
    return out


_STARTED = time.time()
