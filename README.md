# PC Tuner: a Claude skill

Helps you undervolt or overclock your own Windows PC, benchmarks every step, and recommends the best **stable** setting it found.

> **Use at your own risk.** Tuning can freeze or restart your PC and lose unsaved work. Overclocking may affect your warranty. Back up anything important first.

> **Early version.** CPU tuning has been used from start to finish on one laptop (Intel Core i9-14900HX): about 11% more all-core speed at the same power, and one-core peaks of about 92 °C instead of 97–98 °C. Your results will differ. The automatic GPU search has so far only been run on a simulated GPU, and AMD CPUs are untested. Reports from other machines are welcome.

## What it does

| Part | How |
|---|---|
| NVIDIA GPU | Automatic search for a clock offset and clock cap. A restart clears it. |
| CPU voltage (Intel, AMD) | You change the value in ThrottleStop, XTU, Ryzen Master or the BIOS; the skill tests each step. |
| AMD and Intel GPUs | You change the value in the driver app; the skill tests each step. |

Before CPU tuning, it writes a rescue file that turns tuning tools off, even from Safe Mode or the recovery Command Prompt.

It also reads your crash history, spots tuning that is already active, and remembers which setting was being tested if the PC crashes.

## Requirements

- Windows 10 or 11
- Python 3.9 or later (no extra packages)
- Claude with skills enabled and able to run commands on your PC, such as Claude Code

## Install

Copy the `pc-tuner` folder into your skills folder:

```powershell
Copy-Item -Recurse .\pc-tuner "$HOME\.claude\skills\pc-tuner"
```

Then ask Claude something like *"my laptop runs hot, can you undervolt it?"*

## Use the scripts without Claude

```powershell
python pc-tuner\scripts\detect.py
python pc-tuner\scripts\bench.py cpu --seconds 60 --label stock
python pc-tuner\scripts\bench.py gpu --seconds 30 --label stock
python pc-tuner\scripts\killswitch.py arm                    # before any CPU change
python pc-tuner\scripts\report.py cpu
python pc-tuner\scripts\gpu_tune.py sweep --goal balanced   # as administrator
python pc-tuner\scripts\gpu_tune.py reset                   # as administrator
```

Results are stored only on your PC, in `~/pc-tuner`. The scripts send nothing over the internet.

## Limits

- No test can prove a tune is perfect or permanently stable.
- The CPU test does not use heavy AVX instructions, and the GPU test is compute only. Confirm a final tune with games and tools such as OCCT.

## Licence

[MIT](LICENSE)
