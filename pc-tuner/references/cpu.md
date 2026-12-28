# CPU tuning

Contents: 1 Windows settings · 2 Intel undervolt · 3 AMD Curve Optimizer · 4 Overclocking · 5 Recovery

Locks, menus and tool support differ by model and BIOS version. Look up the exact model before telling the user that something is or isn't possible.

## 1. Windows settings (no voltage change, start here)

For a hot laptop this can be enough. It cannot make the CPU unstable.

Back up first, and keep the plan's GUID for undoing:

```powershell
powercfg /getactivescheme
powercfg /export "$HOME\pc-tuner\power-plan-backup.pow" SCHEME_CURRENT
```

Cap the maximum speed on mains power (try 99, 95, 90 and benchmark each):

```powershell
powercfg /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR PROCTHROTTLEMAX 99
powercfg /setactive SCHEME_CURRENT
```

99 turns off turbo on many CPUs: a big drop in heat, and a big drop in single-core speed. Show both scores (`score` and `single_thread_score`) so the user sees the trade. Undo by setting the old value, usually 100.

Many laptops also offer CPU power limits in the maker's app (Vantage, Armoury Crate and so on). Lower limits are safe; ask before raising any.

## 2. Intel undervolt

**Is it possible?** Many laptops block voltage changes with a BIOS option, often called Undervolt Protection, CPU Lock or Overclocking Lock. Some models expose a switch for it; on others there is no supported way. Don't suggest modified BIOS files or hidden-variable editing: a mistake can leave the PC unable to start. If it is locked, use section 1.

Two security points to explain before the user decides:
- Undervolt Protection exists to block an attack (Plundervolt) that manipulates voltage to break secure enclaves. For a home gaming PC the risk is small, but it is their choice.
- Memory integrity (Core Isolation) and virtualization can also block these tools. Recommend leaving memory integrity on and accepting section 1 instead.

**Is the CPU healthy?** Desktop 13th/14th gen Core chips had a fault (Vmin shift) that causes permanent instability. They need a BIOS with microcode 0x12B or later before any tuning. Intel says mobile chips, including HX, are not affected. Errors at stock settings mean support or warranty, not tuning.

**Steps** (ThrottleStop's FIVR window, XTU, or the BIOS; use one tool only):

1. Leave "apply at startup" off. Use ThrottleStop's "OK – Do not save voltages immediately" so a restart clears a bad value.
2. Set core and cache offset to the same value, starting at −30 mV. On hybrid chips (12th gen and later) leave the E-core cache alone at first.
3. Confirm it took effect before every test. In ThrottleStop's FIVR window, the table at the top right must show the offset, **Apply** must be greyed out (lit means the change is only typed in), and "OK - Do not save voltages" must be selected. If the table stays at 0, voltage is locked.
   ThrottleStop runs as administrator, so you can't click or type in it. If you have screen access you may be able to read it with a screenshot; otherwise ask for one, or for the values in the table.
4. Run `bench.py cpu --seconds 60 --label "core/cache -30 mV"`.
5. Go down 10–15 mV at a time, and from about −60 mV by 10. From there, also run `bench.py cpu --mode percore --seconds 2` at each step. Many chips fail between −70 and −130 mV, but some much earlier. Never jump to a number found online, or to one the user remembers from before: it may have been cleared by a restart and never really tested. Stop when a step adds no more than the noise; going deeper only adds risk.
6. On the first failure, return to the last good value and add back at least 15 mV. Then run the long tests in SKILL.md section 5.

**If one core still runs hot.** With all cores busy, a power limit usually caps the speed, so an undervolt mostly adds speed there. A single busy core boosts until it reaches the heat limit and uses up whatever room the undervolt gave it. To cool it, lower the top speed: in ThrottleStop's Turbo Groups, bring the highest ratios (the first one or two groups) down by 2–4 at a time towards the all-core ratio, and test each step. Often little or no measurable speed is lost, because heat was already holding the core back. Never raise the ratios for this. Compare the `Peaks` and `Slowed by heat` columns of `report.py cpu`, not a single reading.

Hardware errors with Event ID 19 and "Internal parity error" on a performance core are a typical sign of too little voltage. `cpu_apic_ids` in `detect.py` shows which cores. A few cores failing repeatedly are usually the ones that boost highest.

If scores drop while no error appears, the CPU may be protecting itself by slowing down. That setting is too low as well.

## 3. AMD Curve Optimizer

**Desktop Ryzen (5000 and later):** BIOS (PBO → Curve Optimizer) or Ryzen Master, if the board and CPU support it. Start with all cores at −10, then −15, −20. X3D chips may allow less.

**Laptop Ryzen:** often locked. Some models offer it in the BIOS or the maker's app. Third-party tools that write to the chip directly depend on the exact CPU; check its current documentation first.

Curve Optimizer mostly fails on one core at light load, so `bench.py cpu --mode percore` matters more than the all-core test. Follow with CoreCycler. If one core fails, raise only that core by 3–5.

## 4. Overclocking

Mostly for desktops with unlocked parts (Intel K with a Z board, most Ryzen) and good cooling.

- Undervolt first. Modern CPUs boost further by themselves when cooler, which often beats a fixed overclock.
- Raise one multiplier step (100 MHz) at a time, with voltage unchanged. Stop when a test fails or temperature stays within 5 °C of the CPU's limit.
- Ask before raising voltage and look up the maker's safe limit for the exact CPU. High voltage wears chips out permanently, and no benchmark shows that.
- RAM: turning on XMP or EXPO is a reasonable step. Run a memory test afterwards. Don't guide manual timings unless the user knows how to clear the CMOS.

Temperature: Windows gives no reliable CPU temperature without extra software. With ThrottleStop, have the user tick "Log File" and pass its log folder (`LogFileDirectory` in ThrottleStop.ini) as `bench.py cpu --ts-log "<folder>"`; `report.py cpu` then shows temperature and power, once the log has caught up (up to a minute). `EDP` in the log means a current or power limit, `TEMP` means heat. A CPU held back by `EDP` while cool gains speed from an undervolt. If the figures stay empty, or with other tools, ask the user to read the peak from HWiNFO or the tuning tool. `speed_vs_base_percent` falling over a long run suggests throttling.

## 5. Recovery

Give the user these steps before testing.

1. **Frozen:** hold the power button for 10 seconds, then start again. An unsaved offset is gone.
2. **Windows starts, but crashes soon after:** run `PC-TUNER-RESCUE.cmd` on the Desktop, approve the prompt, restart.
3. **Crashes before that is possible:** interrupt startup three times in a row (hold the power button when the logo appears) to open recovery. Choose Troubleshoot > Advanced options > Startup Settings > Restart, then 4 for Safe Mode, and run the same file.
4. **Safe Mode crashes too:** from the same Advanced options choose Command Prompt and run the file by its path, for example `C:\Users\<name>\pc-tuner\RESCUE.cmd`. The drive letter may differ there; try D: or E:.
5. **Still crashing:** the cause is not a Windows tool. Load BIOS defaults (on a desktop, clear-CMOS if the BIOS won't open). If it crashes at full defaults, stop tuning, update the BIOS, test the memory and contact the maker with the dates and errors from `detect.py`.

If the drive is encrypted, steps 3 and 4 may ask for a BitLocker recovery key, which must be saved somewhere other than this PC.

`RESCUE.cmd` renames ThrottleStop's program and settings file, and disables the startup tasks and Intel XTU services found when it was written. `RESCUE.cmd undo` brings the tools back but not the old ThrottleStop settings. Run `killswitch.py arm` again if tools are moved or added.
