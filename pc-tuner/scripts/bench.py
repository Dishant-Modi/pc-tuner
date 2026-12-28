"""Benchmark the CPU or GPU and check every result for calculation errors.

  python bench.py cpu --seconds 60 --label "core -50 mV"
  python bench.py cpu --mode percore --seconds 10      (seconds per logical processor)
  python bench.py gpu --seconds 30 --label stock

Exit code 0 = passed, 1 = unstable, 2 = could not run or stopped for heat.
"""
import argparse
import ctypes as C
import hashlib
import json
import multiprocessing as mp
import os
import random
import re
import statistics
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

import common as c
import killswitch

# ---------------------------------------------------------------- CPU

_R = random.Random(20240607)
BLOCK = _R.randbytes(1 << 20)
TEXT = _R.randbytes(4096) * 32
BASE, EXP, MOD = (_R.getrandbits(2048) | 1 for _ in range(3))


def cpu_unit():
    """One fixed piece of mixed work. The same input must always give the same answer."""
    h = hashlib.sha256(BLOCK).digest()
    p = pow(BASE, EXP, MOD)
    x = 0.5
    for _ in range(4000):
        x = 3.9 * x * (1.0 - x)  # chaotic: one wrong bit changes the answer
    ok = zlib.decompress(zlib.compress(TEXT, 6)) == TEXT
    return hashlib.sha256(h + str(p).encode() + repr(x).encode() + bytes([ok])).hexdigest()


def cpu_worker(expected, barrier, seconds, core, burst, queue):
    try:
        if core is not None and os.name == "nt":
            k = C.windll.kernel32
            k.GetCurrentProcess.restype = C.c_void_p
            k.SetProcessAffinityMask.argtypes = [C.c_void_p, C.c_size_t]
            if not k.SetProcessAffinityMask(k.GetCurrentProcess(), 1 << core):
                raise OSError("could not pin to processor")
        cpu_unit()
        barrier.wait(120)
        units = errors = 0
        start = time.perf_counter()
        while time.perf_counter() - start < seconds:
            errors += cpu_unit() != expected
            units += 1
            if burst and units % 8 == 0:
                time.sleep(0.15)  # idle-to-boost jumps expose undervolts that steady load hides
        queue.put((core, units / (time.perf_counter() - start), errors, None))
    except Exception as e:
        barrier.abort()  # release the other workers at once
        queue.put((core, 0, 0, repr(e)))


def cpu_round(expected, cores, seconds, burst=False):
    q = mp.Queue()
    barrier = mp.Barrier(len(cores))
    procs = [mp.Process(target=cpu_worker, args=(expected, barrier, seconds, k, burst, q)) for k in cores]
    for p in procs:
        p.start()
    results, deadline = [], time.time() + seconds + 150
    while len(results) < len(procs) and time.time() < deadline:
        try:
            results.append(q.get(timeout=1))
        except Exception:
            if any(p.exitcode not in (None, 0) for p in procs):
                break
    if len(results) < len(procs):  # a worker died without reporting; don't wait for the rest
        for p in procs:
            p.terminate()
    for p in procs:
        p.join(5)
        if p.is_alive():
            p.kill()
    return results, len(procs) - len(results)


class CpuClock(threading.Thread):
    """Speed relative to base clock, from a counter Windows exposes without admin rights."""

    def __init__(self):
        super().__init__(daemon=True)
        self.active, self.perf, self.proc = threading.Event(), [], None

    def run(self):
        # One long-lived reader: starting PowerShell repeatedly is too slow while every core is busy.
        script = ("while($true){$r=Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation | "
                  "Where-Object Name -eq '_Total'; [Console]::Out.WriteLine($r.PercentProcessorPerformance);"
                  "[Console]::Out.Flush(); Start-Sleep -Milliseconds 1000}")
        try:
            self.proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                         creationflags=getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0))
        except OSError:
            return
        for line in self.proc.stdout:
            if self.active.is_set() and line.strip().isdigit():
                self.perf.append(int(line))

    def stop(self):
        self.active.clear()
        if self.proc:
            self.proc.kill()


def throttlestop_log(folder, start, end):
    """Hottest and average readings ThrottleStop logged between two moments, or {}."""
    files = [p for p in Path(folder).glob("*.txt") if p.stat().st_mtime >= start]
    lo, hi = (time.strftime("%H:%M:%S", time.localtime(t)) for t in (start, end))
    cols, rows = [], []
    for f in files:
        for line in f.read_text(errors="replace").splitlines():
            w = line.split()
            if w[:1] == ["DATE"]:  # not "TEMP": heat-limited lines contain that word too
                cols = w
            elif cols and len(w) >= len(cols):
                # Lines gain extra words (EDP, PL1, TEMP...) while something limits the CPU.
                row = {**dict(zip(cols, w)), "limits": w[len(cols):]}
                t = next((x for x in w if re.fullmatch(r"\d\d:\d\d:\d\d", x)), None)
                if t and (lo <= t <= hi if lo <= hi else t >= lo or t <= hi):
                    rows.append(row)

    def values(key):
        out = []
        for r in rows:
            try:
                out.append(float(r[key]))
            except (KeyError, ValueError):
                pass
        return out
    temp, watts = values("TEMP"), values("POWER")
    return {"max_temp": max(temp) if temp else None, "mean_temp": round(statistics.mean(temp), 1) if temp else None,
            "watts": round(statistics.mean(watts), 1) if watts else None, "log_rows": len(rows),
            "limited_by_percent": {k: round(100 * sum(k in r["limits"] for r in rows) / len(rows))
                                   for k in sorted({x for r in rows for x in r["limits"]})}}


def bench_cpu(a):
    expected = cpu_unit()
    if any(cpu_unit() != expected for _ in range(5)):
        return {"passed": False, "reason": "wrong results before the load even started"}
    n = os.cpu_count() or 1
    if a.mode == "percore":
        bad, scores = [], {}
        for k in range(min(n, 64)):
            res, lost = cpu_round(expected, [k], a.seconds, burst=True)
            if lost or res[0][2] or res[0][3]:
                bad.append(k)
            else:
                scores[k] = round(res[0][1], 1)
        return {"passed": not bad, "failed_processors": bad, "score": sum(scores.values()),
                "scores_by_processor": scores}
    clock = CpuClock()
    clock.start()
    clock.active.set()
    began = time.time()
    try:
        heavy, lost = cpu_round(expected, [None] * n, a.seconds)
    finally:
        clock.stop()
    ended = time.time()
    burst, lost2 = cpu_round(expected, [None] * n, max(5, a.seconds // 4), burst=True)
    rows = heavy + burst
    errors = sum(r[2] for r in rows)
    failures = [r[3] for r in rows if r[3]]
    # One-core heat jumps around by several degrees from run to run, so measure it more than once.
    single, windows, lost3 = [], [], 0
    for _ in range(a.heat_runs):
        time.sleep(10)
        t = time.time()
        rows1, gone = cpu_round(expected, [None], 8)
        windows.append([t, time.time()])
        single += rows1
        lost3 += gone
    errors += sum(r[2] for r in single)
    failures += [r[3] for r in single if r[3]]
    return {"passed": not (errors or failures or lost or lost2 or lost3),
            "score": round(sum(r[1] for r in heavy), 1),
            "single_thread_score": round(statistics.mean(r[1] for r in single), 1) if single else None,
            "errors": errors, "crashed_workers": lost + lost2 + lost3, "worker_messages": failures[:3],
            "speed_vs_base_percent": round(statistics.mean(clock.perf)) if clock.perf else None,
            # ThrottleStop writes its log up to a minute late, so report.py reads these windows afterwards.
            **({"ts_log": a.ts_log, "heavy_window": [began, ended], "single_windows": windows}
               if a.ts_log else {})}


# ---------------------------------------------------------------- GPU (OpenCL, ships with the driver)

KERNEL_ID = "v1"
KERNEL = """
__kernel void burn(__global uint4* out) {
  uint g = (uint)get_global_id(0);
  uint4 x = (uint4)(g, g + 1u, g + 2u, g + 3u) * 2654435761u + 12345u;
  float4 f = convert_float4(x & 1023u) * 0.001f;
  for (int i = 0; i < 1024; i++) {
    f = mad(f, (float4)(0.98f), (float4)(0.013f));
    f = mad(f, (float4)(-0.97f), (float4)(1.07f));
    x = x * 1664525u + 1013904223u;
    x ^= x >> 13;
  }
  out[g] = x ^ as_uint4(f);
}
__kernel void check(__global const uint4* a, __global const uint4* b, __global uint* bad) {
  size_t g = get_global_id(0);
  if (any(a[g] != b[g])) atomic_inc(bad);
}
__kernel void fill(__global uint4* m) {
  uint g = (uint)get_global_id(0);
  m[g] = (uint4)(g, ~g, g * 2654435761u, g ^ 0xA5A5A5A5u);
}
__kernel void verify(__global const uint4* m, __global uint* bad, uint mask, uint mul) {
  uint g = ((uint)get_global_id(0) * mul) & mask;
  if (any(m[g] != (uint4)(g, ~g, g * 2654435761u, g ^ 0xA5A5A5A5u))) atomic_inc(bad);
}
"""


class CL:
    def __init__(self):
        L = self.L = C.WinDLL("OpenCL.dll") if os.name == "nt" else C.CDLL("libOpenCL.so.1")
        P, U, Z, Q = C.c_void_p, C.c_uint, C.c_size_t, C.c_uint64
        PP = C.POINTER
        for name, res, args in (
            ("clGetPlatformIDs", C.c_int, [U, P, P]),
            ("clGetDeviceIDs", C.c_int, [P, Q, U, P, P]),
            ("clGetDeviceInfo", C.c_int, [P, U, Z, P, P]),
            ("clCreateContext", P, [P, U, P, P, P, P]),
            ("clCreateCommandQueue", P, [P, P, Q, P]),
            ("clCreateProgramWithSource", P, [P, U, P, P, P]),
            ("clBuildProgram", C.c_int, [P, U, P, C.c_char_p, P, P]),
            ("clCreateKernel", P, [P, C.c_char_p, P]),
            ("clCreateBuffer", P, [P, Q, Z, P, P]),
            ("clSetKernelArg", C.c_int, [P, U, Z, P]),
            ("clEnqueueNDRangeKernel", C.c_int, [P, P, U, P, PP(Z), P, U, P, P]),
            ("clEnqueueReadBuffer", C.c_int, [P, P, U, Z, Z, P, U, P, P]),
            ("clEnqueueWriteBuffer", C.c_int, [P, P, U, Z, Z, P, U, P, P]),
            ("clFinish", C.c_int, [P]),
        ):
            f = getattr(L, name)
            f.restype, f.argtypes = res, args
        self.dev, self.name, self.driver, self.vram = self.pick()
        e = C.c_int()
        dev = (P * 1)(self.dev)
        self.ctx = self.made(L.clCreateContext(None, 1, dev, None, None, C.byref(e)), e)
        self.q = self.made(L.clCreateCommandQueue(self.ctx, self.dev, 0, C.byref(e)), e)
        src = (C.c_char_p * 1)(KERNEL.encode())
        prog = self.made(L.clCreateProgramWithSource(self.ctx, 1, src, None, C.byref(e)), e)
        self.ok(L.clBuildProgram(prog, 1, dev, b"", None, None))
        self.k = {n: self.made(L.clCreateKernel(prog, n.encode(), C.byref(e)), e)
                  for n in ("burn", "check", "fill", "verify")}

    def ok(self, rc):
        if rc:
            raise RuntimeError(f"OpenCL error {rc}")

    def made(self, h, e):
        self.ok(e.value)
        return h

    def info(self, dev, key):
        b = C.create_string_buffer(256)
        self.ok(self.L.clGetDeviceInfo(dev, key, 256, b, None))
        return b

    def pick(self):
        n = C.c_uint()
        self.ok(self.L.clGetPlatformIDs(0, None, C.byref(n)))
        plats = (C.c_void_p * n.value)()
        self.ok(self.L.clGetPlatformIDs(n, plats, None))
        found = []
        for p in plats:
            m = C.c_uint()
            if self.L.clGetDeviceIDs(p, 4, 0, None, C.byref(m)):
                continue
            devs = (C.c_void_p * m.value)()
            self.ok(self.L.clGetDeviceIDs(p, 4, m, devs, None))
            for d in devs:
                vram = C.cast(self.info(d, 0x101F), C.POINTER(C.c_uint64))[0]
                shared = C.cast(self.info(d, 0x1035), C.POINTER(C.c_uint))[0]
                # Prefer a graphics card with its own memory over graphics built into the CPU.
                found.append((not shared, vram, d, self.info(d, 0x102B).value.decode(errors="replace"),
                              self.info(d, 0x102D).value.decode(errors="replace")))
        if not found:
            raise RuntimeError("no OpenCL graphics device")
        _, vram, d, name, drv = max(found, key=lambda f: f[:2])
        return d, name, drv, vram

    def buf(self, size):
        e = C.c_int()
        return self.made(self.L.clCreateBuffer(self.ctx, 1, size, None, C.byref(e)), e)

    def run(self, kernel, size, *args):
        k = self.k[kernel]
        for i, v in enumerate(args):
            v = C.c_uint(v) if kernel == "verify" and i >= 2 else C.c_void_p(v)
            self.ok(self.L.clSetKernelArg(k, i, C.sizeof(v), C.byref(v)))
        self.ok(self.L.clEnqueueNDRangeKernel(self.q, k, 1, None, C.byref(C.c_size_t(size)), None, 0, None, None))

    def finish(self):
        self.ok(self.L.clFinish(self.q))

    def read(self, buf, size):
        b = C.create_string_buffer(size)
        self.ok(self.L.clEnqueueReadBuffer(self.q, buf, 1, 0, size, b, 0, None, None))
        return b.raw

    def write(self, buf, data):
        self.ok(self.L.clEnqueueWriteBuffer(self.q, buf, 1, 0, len(data), data, 0, None, None))


class GpuWatch(threading.Thread):
    def __init__(self, nv, limit):
        super().__init__(daemon=True)
        self.nv, self.limit, self.done = nv, limit, threading.Event()
        self.phase, self.rows, self.hot = "warmup", [], False

    def run(self):
        while self.nv and not self.done.wait(0.5):
            s = self.nv.sample()
            self.rows.append((self.phase, s))
            if s["temp"] is not None and s["temp"] >= self.limit:
                self.hot = True

    def stat(self, phase, key, fn):
        v = [s[key] for p, s in self.rows if p == phase and s[key] is not None]
        return round(fn(v), 1) if v else None


def bench_gpu(a):
    cl, nv = CL(), c.open_nvml()
    if nv and "NVIDIA" not in cl.name.upper():
        nv = None
    items = 1 << 18
    out, ref, bad = cl.buf(items * 16), cl.buf(items * 16), cl.buf(4)
    cl.write(bad, bytes(4))
    cl.run("burn", items, ref)
    digest = hashlib.sha256(cl.read(ref, items * 16)).hexdigest()

    # The known-good answer is recorded once at stock settings and reused afterwards.
    refs_file = c.STATE / "gpu_reference.json"
    refs = json.loads(refs_file.read_text()) if refs_file.exists() else {}
    key = f"{cl.name}|{cl.driver}|{KERNEL_ID}"
    if key not in refs:
        try:
            stock = nv is None or nv.get_offset(c.CORE)["offset"] == 0
        except c.NvmlError:
            stock = True
        if stock:
            refs[key] = digest
            c.write_synced(refs_file, json.dumps(refs, indent=1))
    elif refs[key] != digest:
        return {"passed": False, "device": cl.name, "reason": "wrong result compared with stock settings"}

    watch = GpuWatch(nv, a.max_temp)
    watch.start()

    def load(phase, seconds, light=False):
        watch.phase = phase
        start, n = time.perf_counter(), 0
        batch = 1
        while time.perf_counter() - start < seconds and not watch.hot:
            t = time.perf_counter()
            for _ in range(batch):
                cl.run("burn", items, out)
                cl.run("check", items, out, ref, bad)
            cl.finish()
            n += batch
            took = time.perf_counter() - t
            if light:
                time.sleep(0.01)  # low power draw lets the clock climb to its highest point
            elif took < 0.05:
                batch = min(batch * 2, 512)  # stay far below the ~2 s Windows driver timeout
            elif took > 0.3 and batch > 1:
                batch //= 2
        return n / (time.perf_counter() - start)

    load("warmup", max(3, a.seconds // 5))
    score = load("heavy", a.seconds)
    load("light", max(4, a.seconds // 3), light=True)
    watch.phase = "memory"
    size = 1 << 28
    while size > cl.vram // 4:
        size >>= 1
    cells = size // 16
    mem = cl.buf(size)
    cl.run("fill", cells, mem)
    cl.finish()
    start, passes = time.perf_counter(), 0
    while time.perf_counter() - start < max(4, a.seconds // 4) and not watch.hot:
        cl.run("verify", cells, mem, bad, cells - 1, 1)
        cl.run("verify", cells, mem, bad, cells - 1, 40503)  # odd stride: visits every cell out of order
        cl.finish()
        passes += 2
    mem_speed = passes * size / (time.perf_counter() - start) / 1e9
    errors = int.from_bytes(cl.read(bad, 4), "little")
    watch.done.set()
    watch.join(2) if watch.is_alive() else None
    watts = watch.stat("heavy", "watts", statistics.mean)
    return {"passed": not errors and not watch.hot, "device": cl.name, "score": round(score, 1),
            "memory_score_gb_s": round(mem_speed, 1), "errors": errors, "too_hot": watch.hot,
            "watts": watts, "score_per_watt": round(score / watts, 2) if watts else None,
            "max_temp": max((s["temp"] or 0 for _, s in watch.rows), default=None),
            "core_mhz": watch.stat("heavy", "core", statistics.median),
            "peak_core_mhz": watch.stat("light", "core", max),
            "power_limit_w": nv.power_limit() if nv else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", choices=["cpu", "gpu"])
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--mode", choices=["all", "percore"], default="all", help="CPU only")
    ap.add_argument("--label", default="unlabelled", help="the setting under test, e.g. 'core -50 mV'")
    ap.add_argument("--max-temp", type=int, default=87, help="stop the GPU test at this temperature (NVIDIA)")
    ap.add_argument("--heat-runs", type=int, default=3, help="CPU: how often to repeat the one-core heat test")
    ap.add_argument("--ts-log", help="CPU: ThrottleStop log folder, so report.py can add temperature and power")
    ap.add_argument("--no-journal", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.seconds < 1:
        ap.error("--seconds must be at least 1")
    if not a.no_journal:
        crash = c.collect_crash()
        if crash:
            print(f"Note: the PC or the test died during: {crash.get('label')}", file=sys.stderr)
        if a.target == "cpu" and not a.label.lower().startswith("stock"):
            reason = killswitch.check_ready()
            if any(e["kind"] == "crashed" and e.get("target") == "cpu" and e.get("label") == a.label
                   for e in c.read_journal()):
                reason = f"'{a.label}' already crashed this PC once. Choose a milder setting."
            if reason:
                print(json.dumps({"target": "cpu", "label": a.label, "passed": False, "not_run": reason}))
                sys.exit(2)
        c.begin({"target": a.target, "label": a.label})
    began, code = time.time(), 0
    try:
        r = bench_cpu(a) if a.target == "cpu" else bench_gpu(a)
    except Exception as e:
        # Losing the device mid-test is how an unstable GPU usually shows itself.
        r = {"passed": False, "reason": f"{type(e).__name__}: {e}"}
        code = 2 if isinstance(e, OSError) else 1
    r["hardware_events"] = c.hardware_events(began)
    if r["hardware_events"]:
        r["passed"] = False
    r = {"target": a.target, "label": a.label, "mode": a.mode, "seconds": a.seconds, "on_ac": c.on_ac(), **r}
    if not a.no_journal:
        c.journal({"kind": "bench", **r})
        c.finish()
    print(json.dumps(r))
    sys.exit(2 if r.get("too_hot") else code or (0 if r["passed"] else 1))


if __name__ == "__main__":
    mp.freeze_support()
    main()
