"""Find, apply or remove an NVIDIA GPU tune. Nothing here survives a restart.

  python gpu_tune.py status
  python gpu_tune.py sweep --goal balanced          (administrator, on mains power)
  python gpu_tune.py apply                          (administrator; uses the sweep's result)
  python gpu_tune.py reset                          (administrator)

A sweep returns the GPU to stock when it ends. Create ~/pc-tuner/STOP to end one early.
Add --simulate-limit N to try the search without touching hardware (fails above +N MHz).
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import common as c

RESULT = c.STATE / "gpu_result.json"
LOG = c.STATE / "sweep.log"


def log(msg):
    line = f"{c.now()} {msg}"
    print(line, flush=True)
    c.write_synced(LOG, line + "\n", "a")


class Real:
    def __init__(self):
        self.nv = c.open_nvml()
        if not self.nv:
            sys.exit("No NVIDIA GPU or driver found. See references/gpu.md for AMD and Intel.")

    def limits(self, kind):
        return self.nv.get_offset(kind)

    def apply(self, core, mem, cap):
        self.nv.set_offset(c.CORE, core)
        self.nv.set_offset(c.MEM, mem)
        self.nv.set_cap(cap)
        got = self.nv.get_offset(c.CORE)["offset"], self.nv.get_offset(c.MEM)["offset"]
        if got != (core, mem):
            raise RuntimeError(f"the driver kept offsets {got} instead of {(core, mem)}")

    def reset(self):
        """Try all three even if one fails; report what did not work."""
        problems = []
        for fn, args in ((self.nv.set_cap, (None,)), (self.nv.set_offset, (c.CORE, 0)),
                         (self.nv.set_offset, (c.MEM, 0))):
            try:
                fn(*args)
            except c.NvmlError as e:
                problems.append(str(e))
        return problems

    def bench(self, seconds, max_temp):
        # A separate process, so a driver crash or hang cannot take the sweep down with it.
        cmd = [sys.executable, str(Path(__file__).with_name("bench.py")), "gpu", "--seconds", str(seconds),
               "--max-temp", str(max_temp), "--no-journal"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds * 3 + 120)
            return json.loads(p.stdout.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            return {"passed": False, "reason": "benchmark hung"}
        except (ValueError, IndexError):
            return {"passed": False, "reason": "benchmark crashed: " + p.stderr[-300:]}


class Fake:
    """Pretend GPU for checking the search logic."""

    def __init__(self, limit):
        self.limit, self.s = limit, (0, 0, None)

    def limits(self, kind):
        return {"offset": 0, "min": -1000, "max": 1000}

    def apply(self, *s):
        self.s = s

    def reset(self):
        self.s = (0, 0, None)
        return []

    def bench(self, seconds, max_temp):
        core, mem, cap = self.s
        clock = min(2000 + core, cap or 9999)
        watts = 150 * (clock / (2000 + core)) ** 2.5
        return {"passed": core <= self.limit and mem <= 600, "score": clock / 10, "watts": watts,
                "score_per_watt": clock / 10 / watts, "core_mhz": clock, "max_temp": 70}


class Stopped(Exception):
    pass


def sweep(a, gpu):
    crash = c.collect_crash()
    if crash:
        log(f"The last test never finished: {crash.get('label')}. Treating that setting as unstable.")
    c.STOP.unlink(missing_ok=True)
    trials = []

    def test(core, mem=0, cap=None, seconds=None):
        if c.STOP.exists():
            raise Stopped("STOP file found")
        if not a.simulate_limit and c.on_ac() is False:
            raise Stopped("the charger was unplugged")
        label = f"core +{core} MHz, memory +{mem} MHz, cap {cap or 'none'}"
        c.begin({"target": "gpu", "label": label, "core": core, "mem": mem, "simulated": bool(a.simulate_limit)})
        gpu.apply(core, mem, cap)
        r = gpu.bench(seconds or a.seconds, a.max_temp)
        c.finish()
        r.update(core=core, mem=mem, cap=cap)
        c.journal({"kind": "sweep", "simulated": bool(a.simulate_limit), "label": label, **r})
        why = "" if r["passed"] else " " + str(r.get("reason") or
              ("too hot" if r.get("too_hot") else f"errors={r.get('errors')} events={r.get('hardware_events')}"))
        log(f"{'pass' if r['passed'] else 'FAIL'} {label}: score {r.get('score')}, {r.get('watts')} W, "
            f"{r.get('core_mhz')} MHz, {r.get('max_temp')} C{why}")
        trials.append(r)
        return r

    base = [test(0) for _ in range(3)]
    if not all(b["passed"] for b in base):
        return {"ok": False, "reason": "The GPU fails at stock settings. Fix that before tuning."}
    scores = sorted(b["score"] for b in base)
    stock = sorted(base, key=lambda b: b["score"])[1]
    noise = (scores[2] - scores[0]) / scores[1]
    log(f"Stock score {scores[1]:.1f}, run-to-run variation {noise:.1%}")
    if noise > 0.05:
        return {"ok": False, "reason": f"Stock results vary by {noise:.1%}, too much to compare settings. "
                                       "Close other programs, let the PC cool and try again."}

    def climb(kind, step, ceiling, fixed_core=0):
        """Raise one offset until it fails, stops helping, or meets a limit; keep a safety margin."""
        # Settings that already took the PC down once are off limits, with a step to spare.
        dead = [e[kind] for e in c.read_journal() if e["kind"] == "crashed" and e.get(kind)
                and e.get("target") == "gpu" and e.get("simulated") == bool(a.simulate_limit)
                and (kind == "core" or e.get("core", 0) <= fixed_core)]
        if dead:
            ceiling = min(ceiling, min(dead) - step)
        good, best = 0, None
        v = step
        while v <= ceiling:
            r = test(v) if kind == "core" else test(fixed_core, v)
            if not r["passed"]:
                return max(0, good - a.margin * step)
            if kind == "mem":
                s = r.get("memory_score_gb_s") or r["score"]
                if best and s < best * 0.99:  # error correction is hiding faults by retrying
                    return max(0, good - step)
                best = max(best or 0, s)
            good, v = v, v + step
        return good

    hw = gpu.limits(c.CORE)["max"]
    core = climb("core", a.core_step, min(a.core_max, hw))
    log(f"Core offset after safety margin: +{core} MHz")
    mem = 0
    if a.memory:
        mem = climb("mem", a.mem_step, min(a.mem_max, gpu.limits(c.MEM)["max"]), core)
        log(f"Memory offset after safety margin: +{mem} MHz")

    options = [test(core, mem)]
    if a.goal != "performance" and options[0]["passed"] and options[0].get("core_mhz"):
        for f in (0.95, 0.90, 0.85, 0.80):
            options.append(test(core, mem, int(options[0]["core_mhz"] * f) // 15 * 15))
    floor = {"performance": 0, "balanced": 0.99, "efficiency": 0.90}[a.goal] * stock["score"]
    usable = [o for o in options if o["passed"] and o["score"] >= floor]
    if a.goal == "performance":
        usable.sort(key=lambda o: -o["score"])
    else:
        usable.sort(key=lambda o: -(o.get("score_per_watt") or 0))
    if not usable:
        return {"ok": False, "reason": "No tested setting met the goal. Stock is the best choice.", "stock": stock}
    pick = usable[0]
    core, mem, cap = pick["core"], pick["mem"], pick["cap"]
    for _ in range(4):
        log(f"Long stability test, {a.soak} s")
        final = test(core, mem, cap, a.soak)
        if final["passed"]:
            break
        core, mem = max(0, core - a.core_step), max(0, mem - a.mem_step)
    else:
        return {"ok": False, "reason": "No candidate passed the long test. Stay on stock.", "stock": stock}
    return {"ok": True, "goal": a.goal, "core": core, "mem": mem, "cap": cap, "stock": stock, "tuned": final,
            "noise": noise, "score_change": final["score"] / stock["score"] - 1,
            "watts_change": final["watts"] / stock["watts"] - 1 if final.get("watts") and stock.get("watts") else None,
            "power_limit_w": final.get("power_limit_w"), "soak_seconds": a.soak,
            "simulated": bool(a.simulate_limit), "time": c.now()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["status", "sweep", "apply", "reset"])
    ap.add_argument("--goal", choices=["efficiency", "balanced", "performance"], default="balanced")
    ap.add_argument("--core-step", type=int, default=30)
    ap.add_argument("--core-max", type=int, default=180)
    ap.add_argument("--memory", action="store_true", help="also raise the memory clock")
    ap.add_argument("--mem-step", type=int, default=200)
    ap.add_argument("--mem-max", type=int, default=1000)
    ap.add_argument("--margin", type=int, default=1, help="steps to back off after the last pass")
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--soak", type=int, default=600)
    ap.add_argument("--max-temp", type=int, default=87)
    ap.add_argument("--core", type=int, help="apply: core offset instead of the sweep result")
    ap.add_argument("--mem", type=int, default=0, help="apply: memory offset, used with --core")
    ap.add_argument("--cap", type=int, help="apply: core clock cap, used with --core")
    ap.add_argument("--simulate-limit", type=int, default=0)
    a = ap.parse_args()
    if min(a.core_step, a.mem_step, a.seconds, a.soak) < 1 or a.margin < 0:
        ap.error("steps and times must be positive")
    gpu = Fake(a.simulate_limit) if a.simulate_limit else Real()

    if a.action == "status":
        out = {"last_result": json.loads(RESULT.read_text()) if RESULT.exists() else None}
        if not a.simulate_limit:
            for k, kind in (("core", c.CORE), ("memory", c.MEM)):
                try:
                    out[k] = gpu.limits(kind)
                except c.NvmlError as e:
                    out[k] = str(e)
            out.update(now=gpu.nv.sample(), power_limit_w=gpu.nv.power_limit())
        print(json.dumps(out, indent=2))
        return
    if not a.simulate_limit and not c.is_admin():
        sys.exit("Administrator rights are needed to change GPU clocks.")

    if a.action == "reset":
        problems = gpu.reset()
        c.journal({"kind": "reset", "problems": problems})
        print("GPU is back to stock." if not problems else "Reset incomplete, restart the PC: " + "; ".join(problems))
        sys.exit(bool(problems))

    if a.action == "apply":
        if a.core is None:
            r = json.loads(RESULT.read_text()) if RESULT.exists() else {}
            if not r.get("ok") or r.get("simulated"):
                sys.exit("No successful sweep to apply. Run a sweep first.")
            core, mem, cap = r["core"], r["mem"], r["cap"]
        else:
            core, mem, cap = a.core, a.mem, a.cap
        if not -500 <= core <= 300 or not -1000 <= mem <= 1500:
            sys.exit("Those offsets are outside the range this tool will set.")
        try:
            gpu.apply(core, mem, cap)
        except (c.NvmlError, RuntimeError) as e:
            gpu.reset()
            sys.exit(f"Not applied, GPU returned to stock: {e}")
        c.journal({"kind": "apply", "core": core, "mem": mem, "cap": cap})
        print(f"Applied core +{core} MHz, memory +{mem} MHz, cap {cap or 'none'}. A restart clears it.")
        return

    if not a.simulate_limit and c.on_ac() is False:
        sys.exit("Plug in the charger first: on battery the GPU is power-limited and results mean nothing.")
    began = time.time()
    c.write_synced(LOG, "")
    RESULT.unlink(missing_ok=True)
    result = {"ok": False, "reason": "interrupted"}
    try:
        result = sweep(a, gpu)
    except Stopped as e:
        result = {"ok": False, "reason": f"Stopped: {e}"}
    except (c.NvmlError, RuntimeError) as e:
        result = {"ok": False, "reason": str(e)}
    finally:
        c.finish()
        problems = gpu.reset()
        if problems:
            result["reset_problems"] = problems
        result["minutes"] = round((time.time() - began) / 60, 1)
        c.write_synced(RESULT, json.dumps(result, indent=2))
        log("Finished, GPU at stock." if not problems else "Finished, but reset failed. Restart the PC.")
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
