"""Print a read-only JSON report of what this PC is and what can be tuned on it."""
import json
import platform
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import common as c


def saved_offsets(text):
    """Voltage offsets stored in a ThrottleStop.ini, in mV. Empty when none were saved."""
    out = {}
    for key, value in re.findall(r"^(FIVRVoltage\w*)=0x([0-9A-Fa-f]+)", text, re.M):
        raw = (int(value, 16) >> 21) & 0x7FF  # 11-bit signed, in 1/1024 V
        mv = round((raw - 2048 if raw > 1023 else raw) / 1.024)
        if mv:
            out[key] = mv
    return out


def throttlestop(paths):
    """ThrottleStop has no installer, so look where Windows remembers it being run."""
    found = []
    for folder in sorted({str(Path(p).parent) for p in paths if p}):
        ini = Path(folder) / "ThrottleStop.ini"
        if ini.exists():
            found.append({"folder": folder, "saved_offsets_mv": saved_offsets(ini.read_text(errors="replace")),
                          "last_saved": time.strftime("%Y-%m-%dT%H:%M", time.localtime(ini.stat().st_mtime))})
    return found


def main():
    if platform.system() != "Windows":
        print(json.dumps({"supported": False, "os": platform.system(),
                          "note": "These scripts target Windows."}))
        return
    queries = {
        "system": "Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,PCSystemType,"
                  "@{n='ram_gb';e={[math]::Round($_.TotalPhysicalMemory/1GB)}}",
        "cpu": "Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,"
               "NumberOfLogicalProcessors,Description",
        "battery": "Get-CimInstance Win32_Battery | Select-Object EstimatedChargeRemaining",
        "vbs": "Get-CimInstance -Namespace root/Microsoft/Windows/DeviceGuard -ClassName Win32_DeviceGuard"
               " | Select-Object VirtualizationBasedSecurityStatus",
        "gpus": "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion",
        "memory": "Get-CimInstance Win32_PhysicalMemory | Select-Object PartNumber,Speed,ConfiguredClockSpeed",
        "bios": "Get-CimInstance Win32_BIOS | Select-Object SMBIOSBIOSVersion,"
                "@{n='date';e={$_.ReleaseDate.ToString('yyyy-MM-dd')}}",
        "tools": "Get-ItemProperty HKLM:/Software/Microsoft/Windows/CurrentVersion/Uninstall/*,"
                 "HKLM:/Software/WOW6432Node/Microsoft/Windows/CurrentVersion/Uninstall/* | Where-Object "
                 "{$_.DisplayName -match 'Afterburner|Extreme Tuning|ThrottleStop|HWiNFO|Ryzen Master|Vantage|"
                 "Legion|Armoury|OCCT|Cinebench|3DMark|FanControl'} | Select-Object DisplayName,DisplayVersion",
        "events": "Get-WinEvent -FilterHashtable @{LogName='System';StartTime=(Get-Date).AddDays(-30);"
                  "ProviderName='Microsoft-Windows-WHEA-Logger','Microsoft-Windows-Kernel-Power',"
                  "'Microsoft-Windows-WER-SystemErrorReporting';Level=1,2,3} | Where-Object {$_.ProviderName "
                  "-notmatch 'Kernel-Power' -or $_.Id -eq 41} | ForEach-Object {$x=[xml]$_.ToXml();"
                  "[pscustomobject]@{time=$_.TimeCreated.ToString('s');id=$_.Id;source=$_.ProviderName;"
                  "apic=($x.Event.EventData.Data | Where-Object {$_.Name -eq 'ApicId'}).'#text'}}",
        "boot": "Get-CimInstance Win32_OperatingSystem | Select-Object @{n='t';e={$_.LastBootUpTime.ToString('s')}}",
        "running": "Get-Process | Where-Object {$_.ProcessName -match 'ThrottleStop|Afterburner|XTU|Ryzen ?Master'}"
                   " | Select-Object ProcessName",
        "ts": "(Get-Item 'HKCU:/Software/Classes/Local Settings/Software/Microsoft/Windows/Shell/MuiCache')"
              ".Property | Where-Object {$_ -match 'ThrottleStop.exe.FriendlyAppName$'} | ForEach-Object "
              "{[pscustomobject]@{p=$_ -replace '.FriendlyAppName$',''}}",
        "plan": None,
    }
    with ThreadPoolExecutor(4) as pool:
        r = dict(zip(queries, pool.map(
            lambda q: c.ps_json(q) if q else c.powershell("powercfg /getactivescheme"), queries.values())))
    first = lambda k: (r[k] or [{}])[0]
    system, cpu, battery, vbs, tools = first("system"), first("cpu"), r["battery"], first("vbs"), r["tools"]
    kinds = {"Microsoft-Windows-WHEA-Logger": "hardware_errors", "Microsoft-Windows-Kernel-Power":
             "unexpected_shutdowns", "Microsoft-Windows-WER-SystemErrorReporting": "blue_screens"}
    events = {}
    for e in r["events"]:
        k = events.setdefault(kinds.get(e["source"], e["source"]), {"count": 0, "days": [], "cpu_apic_ids": []})
        k["count"] += 1
        for key, v in (("days", e["time"][:10]), ("cpu_apic_ids", e.get("apic"))):
            if v and v not in k[key]:
                k[key].append(v)
    report = {
        "supported": True, "system": system, "laptop": bool(battery) or system.get("PCSystemType") == 2,
        "on_ac_power": c.on_ac(), "admin": c.is_admin(), "cpu": cpu,
        "gpus": r["gpus"], "memory": r["memory"], "bios": r["bios"], "power_plan": r["plan"],
        # 2 = running. Memory integrity and other VBS features often block CPU voltage tools.
        "vbs_running": vbs.get("VirtualizationBasedSecurityStatus") == 2,
        "tuning_tools": tools, "tuning_tools_running": sorted({p["ProcessName"] for p in r["running"]}),
        "throttlestop": throttlestop([p["p"] for p in r["ts"]]), "last_boot": first("boot").get("t"),
        "crash_history_30_days": events,
        "last_tuning_crash": next((e for e in reversed(c.read_journal()) if e["kind"] == "crashed"), None),
        "unfinished_test": c.PENDING.exists(),
    }
    nv = c.open_nvml()
    if nv:
        info = {"name": nv.name(), "driver": nv.driver(), "power_limit_w": nv.power_limit(), **nv.sample()}
        for key, kind in (("core_offset", c.CORE), ("memory_offset", c.MEM)):
            try:
                info[key] = nv.get_offset(kind)
            except c.NvmlError as e:
                info[key] = str(e)
        report["nvidia"] = info
    name = cpu.get("Name") or ""
    report["cpu_vendor"] = "amd" if re.search("AMD", name) else "intel" if re.search("Intel", name) else "other"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
