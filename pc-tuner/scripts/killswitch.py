"""Prepare a way out before CPU tuning, and check nothing can cause a crash loop.

  python killswitch.py arm      check the PC and write RESCUE.cmd (also on the Desktop)
  python killswitch.py status   repeat the checks without writing anything

RESCUE.cmd needs no Python. It works in Windows, Safe Mode and the recovery Command Prompt.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

import common as c
import detect

ARMED = c.STATE / "armed.json"
RESCUE = c.STATE / "RESCUE.cmd"
TOOLS = "ThrottleStop|Afterburner|XTU|Ryzen ?Master"


def survey():
    q = c.ps_json
    paths = q("$k='HKCU:/Software/Classes/Local Settings/Software/Microsoft/Windows/Shell/MuiCache';"
              "@((Get-Item $k).Property | Where-Object {$_ -match 'ThrottleStop.exe.FriendlyAppName$'} | "
              "ForEach-Object {$_ -replace '.FriendlyAppName$',''}) + @((Get-Process ThrottleStop).Path) | "
              "Where-Object {$_} | ForEach-Object {[pscustomobject]@{p=$_}}")
    folders = sorted({str(Path(p["p"]).parent) for p in paths if Path(p["p"]).exists()})
    tasks = q(f"Get-ScheduledTask | Where-Object {{$_.State -ne 'Disabled' -and (\"$($_.TaskName) "
              f"$($_.Actions.Execute) $($_.Actions.Arguments)\" -match '{TOOLS}')}} | "
              "Select-Object @{n='name';e={$_.TaskPath+$_.TaskName}}")
    startup = q(f"Get-CimInstance Win32_StartupCommand | Where-Object {{\"$($_.Name) $($_.Command)\" -match "
                f"'{TOOLS}'}} | Select-Object @{{n='name';e={{$_.Name}}}},@{{n='command';e={{$_.Command}}}}")
    services = q("Get-CimInstance Win32_Service | Where-Object {$_.Name -match 'XTU' -and $_.StartMode -ne 'Disabled'}"
                 " | Select-Object @{n='name';e={$_.Name}},@{n='mode';e={$_.StartMode}}")
    misc = (q("[pscustomobject]@{fast=(Get-ItemProperty 'HKLM:/SYSTEM/CurrentControlSet/Control/Session Manager/"
              "Power').HiberbootEnabled; enc=(New-Object -ComObject Shell.Application).NameSpace($env:SystemDrive)"
              ".Self.ExtendedProperty('System.Volume.BitLockerProtection');"
              "desktop=[Environment]::GetFolderPath('Desktop')}") or [{}])[0]
    return {"folders": folders, "tasks": [t["name"] for t in tasks], "startup": startup,
            "services": services, "misc": misc}


def saved_offsets(folders):
    found = {}
    for f in folders:
        ini = Path(f) / "ThrottleStop.ini"
        if ini.exists():
            v = detect.saved_offsets(ini.read_text(errors="replace"))
            if v:
                found[f] = v
    return found


def verdict(s):
    """(problems that must be fixed first, warnings)"""
    stop, warn = [], []
    for f, v in saved_offsets(s["folders"]).items():
        stop.append(f"ThrottleStop has saved voltage offsets in {f}: {v}. Set them to 0 and save, so that a "
                    "restart always returns to stock.")
    auto = [(f"Scheduled task '{t}'", t) for t in s["tasks"]]
    auto += [(f"Startup entry '{t.get('name')}'", f"{t.get('name')} {t.get('command')}") for t in s["startup"]]
    for what, text in auto:
        if "afterburner" in text.lower():
            warn.append(f"{what} starts MSI Afterburner. It cannot change CPU voltage, but make sure it applies no "
                        "GPU overclock at startup.")
        else:
            stop.append(f"{what} starts a CPU tuning tool by itself. Disable it while testing.")
    if any(v["mode"] == "Auto" for v in s["services"]):
        warn.append("Intel XTU's service starts with Windows. Make sure no XTU profile is active. Some laptop makers "
                    "install it for their own app, so leave it in place.")
    if s["misc"].get("fast"):
        warn.append("Fast Startup is on. Use Restart, not Shut down, to clear a setting.")
    enc = s["misc"].get("enc")
    if enc not in (None, 0, 2):  # 0 = encryption not available, 2 = off
        warn.append("The drive looks encrypted. Safe Mode and recovery may ask for the BitLocker recovery key: "
                    "find it at https://aka.ms/myrecoverykey and keep it off this PC before testing.")
    elif enc is None:
        warn.append("Could not tell whether the drive is encrypted. Check for a BitLocker recovery key first.")
    if not c.is_admin():
        warn.append("Checked without administrator rights, so some scheduled tasks may be hidden.")
    return stop, warn


def cmd_text(s):
    esc = lambda x: x.replace("%", "%%")
    kill, undo = [], []
    for f in s["folders"]:
        tail = esc(re.sub(r"^[A-Za-z]:", "", f))  # recovery mode can give the Windows drive another letter
        for a, b in (("ThrottleStop.exe", "ThrottleStop.exe.disabled"), ("ThrottleStop.ini", "ThrottleStop.ini.disabled")):
            # Undo leaves the settings file aside: it may hold the value that crashed the PC.
            for lines, x, y in ((kill, a, b), (undo, b, a))[:1 if a.endswith(".ini") else 2]:
                lines.append(f'for %%d in (C D E F G H) do if exist "%%d:{tail}\\{x}" (del /q "%%d:{tail}\\{y}" 2>nul & '
                             f'ren "%%d:{tail}\\{x}" "{y}" && echo   renamed %%d:{tail}\\{x})')
    for t in s["tasks"]:
        kill.append(f'schtasks /change /tn "{esc(t)}" /disable')
        undo.append(f'schtasks /change /tn "{esc(t)}" /enable')
    for v in s["services"]:
        mode = "auto" if v["mode"] == "Auto" else "demand"
        kill += [f'sc stop "{v["name"]}"', f'sc config "{v["name"]}" start= disabled']
        undo.append(f'sc config "{v["name"]}" start= {mode}')
        if mode == "auto":
            undo.append(f'sc start "{v["name"]}"')
    quiet = lambda ls: [x if x.startswith("for ") else x + " >nul 2>&1" for x in ls]
    return "\r\n".join([
        "@echo off", "chcp 65001 >nul 2>&1", "setlocal",
        "rem Written by pc-tuner. Stops CPU tuning tools from running. 'RESCUE.cmd undo' reverses it.",
        'if /i "%SystemDrive%"=="X:" goto ready',  # recovery environment: already has full rights
        'if defined PC_TUNER_TEST goto ready',
        "fltmc >nul 2>&1 && goto ready",
        "echo Windows will ask for permission...",
        "powershell -NoProfile -Command \"Start-Process -Verb RunAs -FilePath '%~f0' -ArgumentList '%~1 '\"",
        "exit /b", ":ready", 'if /i "%~1"=="undo" goto undo',
        "echo Turning off tuning tools...",
        "if not defined PC_TUNER_TEST taskkill /f /im ThrottleStop.exe >nul 2>&1",
        "if not defined PC_TUNER_TEST taskkill /f /im MSIAfterburner.exe >nul 2>&1",
        *quiet(kill), "echo.", "echo Done. RESTART THE PC NOW: the restart is what clears the voltage.",
        "echo To use ThrottleStop again later, run: RESCUE.cmd undo", "goto end",
        ":undo", "echo Turning tuning tools back on...", *quiet(undo),
        "echo Done. ThrottleStop starts with default settings; the old ones are in ThrottleStop.ini.disabled.", ":end", "if not defined PC_TUNER_TEST pause", ""])


def check_ready():
    """Reason a CPU tuning test must not run yet, or None. Fast enough to run before every test."""
    if not ARMED.exists() or not RESCUE.exists():
        return "The kill switch is not set up. Run: killswitch.py arm"
    saved = saved_offsets(json.loads(ARMED.read_text(encoding="utf-8"))["folders"])
    if saved:
        return f"ThrottleStop has saved offsets ({saved}), which would come back after a crash. Set them to 0 first."
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["arm", "status"])
    a = ap.parse_args()
    s = survey()
    stop, warn = verdict(s)
    out = {"ready": not stop, "must_fix": stop, "warnings": warn, "throttlestop_folders": s["folders"],
           "services_covered": [v["name"] for v in s["services"]]}
    if a.action == "arm":
        text = cmd_text(s)
        c.write_synced(RESCUE, text.replace("\r\n", "\n"))  # text mode writes Windows line endings
        out["rescue_file"] = str(RESCUE)
        desktop = s["misc"].get("desktop")
        if desktop and Path(desktop).is_dir() and "PC_TUNER_HOME" not in os.environ:
            copy = Path(desktop) / "PC-TUNER-RESCUE.cmd"
            copy.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
            out["desktop_copy"] = str(copy)
        if stop:
            ARMED.unlink(missing_ok=True)
        else:
            c.write_synced(ARMED, json.dumps({"time": c.now(), "folders": s["folders"]}))
    else:
        out["armed"] = ARMED.exists()
    print(json.dumps(out, indent=2))
    sys.exit(bool(stop))


if __name__ == "__main__":
    main()
