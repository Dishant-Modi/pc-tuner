# GPU tuning

## NVIDIA (automatic)

How it works: a positive core offset makes the GPU run each clock speed at a lower voltage. With no cap, that is a mild overclock. With a clock cap on top, it is an undervolt: about the same speed for less power. The script uses NVIDIA's own driver library, and a restart clears everything.

1. Ask the user to close MSI Afterburner and similar tools, which would overwrite the settings mid-test.
2. On a laptop, set the performance mode and plug in the charger. Check `power_limit_w` with `gpu_tune.py status`: it changes with the mode, and results only hold for the mode they were measured in.
3. Changing clocks needs administrator rights. After the user has agreed, start the sweep and tell them a Windows prompt will appear, which they must approve themselves:

```powershell
$py = (Get-Command python).Source
Start-Process $py -Verb RunAs -ArgumentList '-B','"<skill folder>\scripts\gpu_tune.py"','sweep','--goal','balanced'
```

4. Follow `~/pc-tuner/sweep.log`. The result lands in `~/pc-tuner/gpu_result.json`. With default settings expect about 30 minutes. To stop early, create the file `~/pc-tuner/STOP`; the sweep ends after the current test and restores stock.
5. To use the result, run `gpu_tune.py apply` the same way. `gpu_tune.py reset` undoes it.

Useful options: `--goal efficiency|balanced|performance`, `--memory` (also raise memory clock; helps games more than the bundled score shows, and is a separate risk, so leave it for a second sweep), `--core-max` (default 180 MHz; raise only if every step passed), `--max-temp` (default 87 °C; never set above the GPU's own limit).

What to expect when reading results:

- A laptop GPU is usually held back by its power limit. There, an offset gives more speed at the same watts, and a cap gives lower watts.
- If the driver reports "not supported" or keeps a different offset, use Afterburner by hand (below).
- Faster video memory hides errors by retrying, so a falling memory score means it is already too high.

**Keeping the tune.** After several good days, the simplest way is MSI Afterburner: enter the core offset, save a profile, and turn on applying it at startup. Afterburner may show memory offsets on a different scale, so benchmark again rather than trusting the number. For a clock cap, use its curve editor (Ctrl+F): flatten the curve after the chosen clock.

## NVIDIA by hand (Afterburner curve)

Open the curve editor, choose a voltage point (0.850–0.900 V is a common start on RTX 30/40), raise it to about the clock seen in the stock test, flatten everything to the right, apply. Benchmark with `bench.py gpu --label "<clock> @ <voltage>"`. Lower the voltage one point at a time until a test fails, then go back two points.

## AMD Radeon (guided)

AMD Software → Performance → Tuning → Custom. Note the defaults first.
Lower the voltage slider (or voltage offset on newer cards) by 20–25 mV per step, benchmark each step, then back off one step. Then try a lower power limit for efficiency. The driver resets tuning after a crash, so check that the values are still set before each test.

`bench.py gpu` works on any OpenCL GPU, but power, temperature and heat cut-off are NVIDIA only. Have the user watch the hotspot temperature and stop the test if it nears the limit AMD Software shows.

## Intel Arc (guided)

Use the performance page in Intel's graphics app: small frequency offset steps, with the same benchmark loop. Built-in Intel graphics are rarely worth tuning.
