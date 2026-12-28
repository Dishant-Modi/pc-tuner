---
name: pc-tuner
description: Undervolt, overclock and benchmark the user's own Windows PC or laptop, then recommend the best stable settings found. Use whenever someone wants to tune their CPU or GPU, undervolt or overclock, lower temperatures, fan noise or power draw, stop thermal throttling, get more FPS from the hardware they have, stress-test a tune, or find out why a tuned PC crashes, even if they only say "my laptop runs hot, can you optimise it". Mentions of ThrottleStop, Intel XTU, MSI Afterburner, Ryzen Master, Curve Optimizer, PBO or voltage offsets are also signs. Not for general Windows clean-up, buying advice, or tuning remote servers.
compatibility: Windows 10/11, Python 3.9+. Automatic GPU tuning needs an NVIDIA GPU; CPU voltage and AMD/Intel GPUs are guided.
---

# PC Tuner

Find a better setting than stock by changing one thing at a time, measuring it, and keeping it only if it is stable and really helps. No finite test proves a tune perfect, so call the result "the best stable setting we found", and say how long it was tested.

What runs how:

| Part | Who changes it |
|---|---|
| NVIDIA GPU clocks, undervolt, clock cap | `scripts/gpu_tune.py`, automatically. Cleared by a restart, which is the safety net. |
| CPU boost and power limits through Windows | Commands in `references/cpu.md` |
| CPU voltage | The user, in the BIOS, ThrottleStop, XTU or Ryzen Master, guided by you. You benchmark each step. |
| AMD or Intel GPU | The user, in the driver's app. You benchmark each step. |
| RAM | Guidance only: a bad memory setting can stop the PC booting or silently corrupt files. |

Run scripts with `python -B <skill folder>/scripts/<name>.py`. Records go to `~/pc-tuner/`.

## 1. Look at the machine

Run `detect.py` (read-only). Then read `references/cpu.md`, `references/gpu.md`, or both, depending on the goal.

Check these before going further, because each one makes tuning pointless or risky:

- **Crash history.** `hardware_errors` (WHEA) means the CPU or a PCIe device already reported faults. Look at `days`:
  - Spread over several days, or recent: don't tune. Find the cause first (existing undervolt or overclock, old BIOS, failing part).
  - All on one past day, and quiet since: ask whether they were tuning that day, and with what settings. If yes, those settings are a known-bad limit. If not, treat it as an unexplained fault: no CPU undervolt or overclock until a long stock test passes.
- **Existing tune.** Tuning tools may already be applying an offset, and measuring "stock" on top of one gives wrong answers. Ask them to set every tool and BIOS option to default first.
- **A tune that isn't really on.** People often believe an offset is active when a restart cleared it, and then credit it for a stable PC. Compare `last_boot`, `tuning_tools_running` and `throttlestop[].saved_offsets_mv`. An empty `saved_offsets_mv` means nothing is reapplied from that folder. Confirm with the applied offset shown in the tool's own monitoring table before trusting any "it's been stable" claim.
- **Battery.** `on_ac_power: false` means heavy power limits. Have them plug in the original charger.
- **Not their machine**, such as a work or school PC: ask whether they are allowed to change it.

## 2. Agree on goal and risk

Ask in one message which goal they want, unless it's clear already:

- **Balanced** (default): stock speed, less heat and power.
- **Efficiency**: up to 10% slower, much cooler and quieter.
- **Performance**: fastest stable result.

"Cooler and faster" on a CPU is the undervolt case: choose the setting with the best score among the stable ones, and break ties by temperature.

On a laptop, recommend undervolting. Cooling and power limits are shared there, so a cooler chip is usually also a faster one, while raising voltage or power mostly adds heat.

Then tell them plainly, and get a clear yes before the first change:

- The PC may freeze or restart during testing. Save work and close programs.
- Overclocking, and undervolting on some brands, can affect the warranty.
- What will be changed, how to undo it, and roughly how long it takes.

This yes covers the changes you described. Ask again before raising voltage, power or temperature limits, changing the BIOS, turning off a security feature, installing software, or making a tune start with Windows.

## 3. Measure stock

Same conditions for every run: charger in, same fan/power mode, other programs closed.

```
python -B scripts/bench.py cpu --seconds 60 --label stock
python -B scripts/bench.py gpu --seconds 30 --label stock
```

Run each three times. The spread between runs is the noise; a gain smaller than the noise is not a gain. (`gpu_tune.py sweep` measures its own GPU baseline.) If stock fails, stop: that is a hardware, driver or cooling problem, not a tuning job.

## 4. Tune one part at a time

**Before any CPU change, set up the kill switch:** `killswitch.py arm`. It checks that nothing would reapply a bad setting after a crash, and writes `RESCUE.cmd` to `~/pc-tuner` and the Desktop. `bench.py cpu` refuses labels other than `stock` until this is done, and refuses a label that already crashed the PC. Fix everything in `must_fix` with the user and pass on every warning. Then have them do a practice run: double-click the rescue file, approve the prompt, then run it with `undo`. A way out nobody has tried isn't one. Give them the recovery steps from `references/cpu.md` section 5 to keep on their phone, because this chat won't be reachable if the PC won't start.

The main protection is that test values are never saved or started with Windows, so a restart clears them. The rescue file is for when that fails. It cannot undo BIOS changes, so don't test voltage in the BIOS if a Windows tool works.

Finish one part and return it to stock before starting the other, or a crash can't be blamed on either. Combine them only at the end.

- **NVIDIA GPU:** follow `references/gpu.md`. The sweep runs by itself.
- **CPU:** follow `references/cpu.md`. For each step, the user sets a value, you confirm it took effect, then run `bench.py cpu --label "<the setting>"`. The label is what identifies the bad setting if the PC goes down. End each turn with the exact next value and clicks, because the user can't act on instructions while you are still working.

Any failed result, hardware event, freeze or restart means the setting is unstable, even once. Go back at least one full step below the last good value; silicon needs slightly more voltage as it ages and in hot weather.

**If the PC crashed:** don't retry the same setting. The next script run records what was being tested and the GPU sweep avoids it. CPU tools may reapply a bad value at startup; recovery steps are in `references/cpu.md`.

## 5. Prove it

Short tests only find settings that are badly wrong. Before recommending one:

1. CPU: `long_test.py --label "<the setting>"` in the background, about 25 minutes. It loads all cores for 10 minutes, then every core alone, and keeps the PC awake. Undervolts often survive full load and fail when a single core boosts high.
2. GPU: the sweep ends with a 10-minute test. The bundled load is compute only, so follow it with an hour of a demanding game or 3DMark.
3. Both tunes together, once each has passed alone.
4. A few days of normal use, including sleep and wake, before anything is set to start with Windows.

The bundled CPU test does not use heavy AVX instructions. For CPU undervolts, also suggest OCCT, y-cruncher or (Ryzen) CoreCycler from their official sites.

## 6. Report

`report.py cpu` and `report.py gpu` print the comparison table. The sweep's result is in `~/pc-tuner/gpu_result.json`.

```
## Recommended tune: <PC model>
**Result:** <speed change> speed, <power change> power, <temperature change>
| Setting | Stock | Recommended |
**Tested:** <what, how long, what passed>
**Not tested yet:** <what is left>
**Undo:** <exact steps>
```

A gain seen in one run may be chance: temperatures especially can look better once and not repeat. Say "one run" until it does, and correct earlier claims that a later run contradicts. Use only measured numbers, and put the noise next to any gain. If nothing beat stock, say so: that is a real result. Leave the PC at stock unless they ask you to apply the tune.
