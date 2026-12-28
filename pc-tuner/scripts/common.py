"""Shared helpers: state folder, crash journal, NVML access, Windows event checks."""
import ctypes as C
import json
import os
import subprocess
import time
from pathlib import Path

# In the home folder, not %LOCALAPPDATA%: packaged desktop apps get a private copy of
# AppData, so an elevated process and a normal one could see different files there.
STATE = Path(os.environ.get("PC_TUNER_HOME") or Path.home() / "pc-tuner")
JOURNAL = STATE / "journal.jsonl"
PENDING = STATE / "pending.json"
STOP = STATE / "STOP"


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def write_synced(path, text, mode="w"):
    """Write and flush to disk, so the record survives a hard crash moments later."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def journal(entry):
    write_synced(JOURNAL, json.dumps({"time": now(), **entry}) + "\n", "a")


def read_journal():
    if not JOURNAL.exists():
        return []
    out = []
    for line in JOURNAL.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass  # a line cut short by a crash
    return out


def begin(entry):
    """Note a risky test before it starts. If the PC dies, the note stays behind."""
    write_synced(PENDING, json.dumps({"time": now(), **entry}))


def finish():
    PENDING.unlink(missing_ok=True)


def collect_crash():
    """Turn a leftover note into a 'crashed' journal entry. Returns it, or None."""
    if not PENDING.exists():
        return None
    try:
        entry = json.loads(PENDING.read_text(encoding="utf-8"))
    except ValueError:
        entry = {}
    started = entry.pop("time", None)
    entry.update(kind="crashed", started=started)
    journal(entry)
    finish()
    return entry


def is_admin():
    try:
        return bool(C.windll.shell32.IsUserAnAdmin())
    except Exception:
        return hasattr(os, "geteuid") and os.geteuid() == 0


def on_ac():
    """True on mains, False on battery, None if unknown."""
    class S(C.Structure):
        _fields_ = [("ac", C.c_ubyte), ("flag", C.c_ubyte), ("pct", C.c_ubyte),
                    ("saver", C.c_ubyte), ("life", C.c_ulong), ("full", C.c_ulong)]
    try:
        s = S()
        if not C.windll.kernel32.GetSystemPowerStatus(C.byref(s)):
            return None
        return {0: False, 1: True}.get(s.ac)
    except Exception:
        return None


def powershell(script, timeout=60):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def ps_json(script):
    out = powershell("$ErrorActionPreference='SilentlyContinue';" + script +
                     " | ConvertTo-Json -Depth 4 -Compress")
    try:
        v = json.loads(out)
    except ValueError:
        return []
    return v if isinstance(v, list) else [v]


def hardware_events(since_epoch):
    """CPU/PCIe hardware errors and display driver resets logged since a moment."""
    secs = max(1, int(time.time() - since_epoch) + 1)
    return ps_json(
        f"$t=(Get-Date).AddSeconds(-{secs});"
        "@(Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$t;"
        "ProviderName='Microsoft-Windows-WHEA-Logger'};"
        "Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$t;ProviderName='nvlddmkm'};"
        "Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$t;ProviderName='Display'})"
        " | Where-Object {$_} | Select-Object @{n='time';e={$_.TimeCreated.ToString('s')}},"
        "Id,@{n='source';e={$_.ProviderName}},@{n='level';e={$_.LevelDisplayName}}")


class NvmlError(Exception):
    def __init__(self, call, code):
        self.code = code
        names = {3: "not supported on this GPU or driver", 4: "administrator rights needed",
                 2: "value rejected", 13: "missing from this driver"}
        super().__init__(f"{call}: {names.get(code, 'NVML error')} ({code})")


class _Offset(C.Structure):  # nvmlClockOffset_v1_t
    _fields_ = [("version", C.c_uint), ("type", C.c_uint), ("pstate", C.c_uint),
                ("offset", C.c_int), ("min", C.c_int), ("max", C.c_int)]


CORE, MEM = 0, 2


class Nvml:
    """First NVIDIA GPU, through the library that ships with the driver."""

    def __init__(self, index=0):
        if os.name == "nt":
            path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvml.dll"
            self.lib = C.CDLL(str(path))
        else:
            self.lib = C.CDLL("libnvidia-ml.so.1")
        self.call("nvmlInit_v2")
        self.dev = C.c_void_p()
        self.call("nvmlDeviceGetHandleByIndex_v2", C.c_uint(index), C.byref(self.dev))

    def call(self, name, *args):
        try:
            fn = getattr(self.lib, name)
        except AttributeError:
            raise NvmlError(name, 13)
        rc = fn(*args)
        if rc:
            raise NvmlError(name, rc)

    def _uint(self, name, *pre):
        v = C.c_uint()
        try:
            self.call(name, self.dev, *pre, C.byref(v))
        except NvmlError:
            return None
        return v.value

    def name(self):
        b = C.create_string_buffer(96)
        self.call("nvmlDeviceGetName", self.dev, b, C.c_uint(96))
        return b.value.decode()

    def driver(self):
        b = C.create_string_buffer(80)
        self.call("nvmlSystemGetDriverVersion", b, C.c_uint(80))
        return b.value.decode()

    def sample(self):
        mw = self._uint("nvmlDeviceGetPowerUsage")
        return {"temp": self._uint("nvmlDeviceGetTemperature", C.c_uint(0)),
                "watts": None if mw is None else mw / 1000,
                "core": self._uint("nvmlDeviceGetClockInfo", C.c_uint(CORE)),
                "mem": self._uint("nvmlDeviceGetClockInfo", C.c_uint(MEM))}

    def power_limit(self):
        mw = self._uint("nvmlDeviceGetEnforcedPowerLimit")
        return None if mw is None else mw / 1000

    def _off(self, kind, value=0):
        return _Offset(C.sizeof(_Offset) | (1 << 24), kind, 0, value, 0, 0)

    def get_offset(self, kind):
        """{'offset','min','max'} in MHz. Raises NvmlError when unreadable."""
        s = self._off(kind)
        self.call("nvmlDeviceGetClockOffsets", self.dev, C.byref(s))
        return {"offset": s.offset, "min": s.min, "max": s.max}

    def set_offset(self, kind, mhz):
        s = self._off(kind, mhz)
        self.call("nvmlDeviceSetClockOffsets", self.dev, C.byref(s))

    def set_cap(self, mhz):
        """Cap the core clock; None removes the cap."""
        if mhz is None:
            self.call("nvmlDeviceResetGpuLockedClocks", self.dev)
        else:
            self.call("nvmlDeviceSetGpuLockedClocks", self.dev, C.c_uint(min(210, mhz)), C.c_uint(mhz))


def open_nvml():
    try:
        return Nvml()
    except (OSError, NvmlError):
        return None
