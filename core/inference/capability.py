"""What this machine can do right now: hardware, load and battery.

A cached snapshot with a TTL; an all-defaults `Capabilities()` is the cold start. Probes no model."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path

from core.types import Capabilities, now_ms
from core import datadir, runtime
from core.util import atomic, shape

__all__ = [
    "DEFAULT_TTL_S",
    "detect",
    "probe",
    "load_cached",
    "save_cache",
]

DEFAULT_TTL_S = 900


def _resolve_cache_path() -> Path:
    """Resolved per call (OPENASSIST_DATA_DIR can change). One file per service: the door and the room share
    `/data` but measure different namespaces."""
    role = runtime.service_role()
    name = f"capabilities-{role}.json" if role else "capabilities.json"
    return datadir.data_root() / name


# Each probe is one narrow OS call wrapped on its own, so one flaky signal degrades only its field.


def _probe_platform() -> tuple[str, str, int]:
    return platform.system().lower(), platform.machine(), (os.cpu_count() or 1)


def _probe_ram_gb(plat: str) -> float:
    if plat == "darwin":
        out = subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            timeout=5,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        return round(int(out.stdout.strip()) / (1024**3), 1)
    if plat == "linux":
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024**2), 1)
        return 0.0
    return 0.0


def _probe_load1() -> float:
    return os.getloadavg()[0]


def _probe_on_battery(plat: str) -> bool:
    if plat == "darwin":
        out = subprocess.run(
            ["pmset", "-g", "batt"],
            timeout=5,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        return "Battery Power" in out.stdout
    if plat == "linux":
        base = Path("/sys/class/power_supply")
        if not base.is_dir():
            return False
        for entry in base.glob("*/status"):
            if entry.read_text().strip().lower() == "discharging":
                return True
        return False
    return False


def probe() -> Capabilities:
    """Always probes, never touches the cache; each fallback is the all-defaults field."""
    d = Capabilities()

    plat, arch, cpu_count = d.platform, d.arch, d.cpu_count
    try:
        plat, arch, cpu_count = _probe_platform()
    except Exception:
        pass

    ram_gb = d.ram_gb
    try:
        ram_gb = _probe_ram_gb(plat)
    except Exception:
        pass

    load1 = d.load1
    try:
        load1 = _probe_load1()
    except Exception:
        pass

    on_battery = d.on_battery
    try:
        on_battery = _probe_on_battery(plat)
    except Exception:
        pass

    return Capabilities(
        platform=plat,
        arch=arch,
        cpu_count=cpu_count,
        ram_gb=ram_gb,
        on_battery=on_battery,
        load1=load1,
    )



def _from_dict(data: dict) -> Capabilities:
    d = Capabilities()
    return Capabilities(
        ts=data.get("ts", d.ts),
        platform=data.get("platform", d.platform),
        arch=data.get("arch", d.arch),
        cpu_count=data.get("cpu_count", d.cpu_count),
        ram_gb=data.get("ram_gb", d.ram_gb),
        on_battery=data.get("on_battery", d.on_battery),
        load1=data.get("load1", d.load1),
    )


def _environment_fingerprint() -> str:
    """What the snapshot was taken *of*: the data directory it lives under."""
    return f"OPENASSIST_DATA_DIR={os.environ.get('OPENASSIST_DATA_DIR', '')}"


def save_cache(caps: Capabilities) -> None:
    """Best effort: a cache that cannot be written is a slower next call, not a failure (the dashboard
    container mounts ./data read-only by design).

    Only a service writes it, through `atomic_write_bytes`, which gives the file its folder's shape. A process in a
    container that claimed no role (a `docker compose exec`, which runs as the service's uid but without its umask)
    probes and keeps the answer to itself: its file, `0644` under a uid the volume's table does not name, is what the
    volume initializer then rewrote (`deploy/journey/uids.py`, "a second run of the volume initializer changes no
    owner or mode")."""
    if runtime.in_container() and runtime.service_role() is None:
        return
    try:
        path = _resolve_cache_path()
        shape.ensure_folder(path.parent)
        payload = caps.to_dict()
        payload["_env"] = _environment_fingerprint()
        atomic.atomic_write_bytes(path, json.dumps(payload, indent=2).encode("utf-8"))
    except OSError:
        return


def load_cached(ttl_s: float) -> Capabilities | None:
    """The cached snapshot if it parses, matches this environment and is younger than `ttl_s`; any failure is
    a miss."""
    path = _resolve_cache_path()
    try:
        data = json.loads(path.read_text())
        caps = _from_dict(data)
    except Exception:
        return None

    if data.get("_env") != _environment_fingerprint():
        return None
    age_s = (now_ms() - caps.ts) / 1000.0
    if age_s < 0 or age_s > ttl_s:
        return None
    return caps


def detect(force: bool = False, ttl_s: float | None = None) -> Capabilities:
    """The cached snapshot within the TTL, else a fresh probe; `force=True` always re-probes."""
    ttl = ttl_s if ttl_s is not None else float(os.environ.get("OPENASSIST_CAPS_TTL", DEFAULT_TTL_S))
    caps = None if force else load_cached(ttl)
    if caps is None:
        caps = probe()
        save_cache(caps)
    return caps
