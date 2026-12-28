"""Compare recorded benchmark runs with the stock run.   python report.py cpu|gpu [--stock LABEL]"""
import argparse
import statistics

import bench
import common as c


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", choices=["cpu", "gpu"])
    ap.add_argument("--stock", default="stock")
    a = ap.parse_args()
    rows = [r for r in c.read_journal() if r.get("target") == a.target and r["kind"] in ("bench", "crashed")
            and r.get("mode", "all") == "all"]
    waiting = 0
    for r in rows:
        if r.get("ts_log") and r.get("heavy_window"):
            heavy = bench.throttlestop_log(r["ts_log"], *r["heavy_window"])
            singles = [bench.throttlestop_log(r["ts_log"], *w) for w in
                       r.get("single_windows") or [r["single_window"]]]
            r.update({k: v for k, v in heavy.items() if v is not None},
                     peaks=[s["max_temp"] for s in singles if s["max_temp"]],
                     slowed=[s["limited_by_percent"].get("TEMP", 0) for s in singles if s["log_rows"]])
            waiting += heavy["log_rows"] < 0.9 * r["seconds"] or len(r["peaks"]) < len(singles)
    groups = {}
    for r in rows:
        groups.setdefault(r.get("label"), []).append(r)
    ok = lambda rs: all(r.get("passed") for r in rs)
    med = lambda rs, k: statistics.median([r[k] for r in rs if r.get(k)] or [0])
    span = lambda v: "-" if not v else f"{min(v)}%" if min(v) == max(v) else f"{min(v)}-{max(v)}%"
    base = groups.get(a.stock)
    if not base or not ok(base):
        raise SystemExit(f"Need a passing run labelled '{a.stock}' to compare with.")
    ref = med(base, "score")
    print("| Setting | Runs | Stable | Score | vs stock | Variation | One-core score | Power W | Max C, all cores | Peaks C, one core | Slowed by heat |\n|---|---|---|---|---|---|---|---|---|---|---|")
    for label, rs in groups.items():
        s = [r["score"] for r in rs if r.get("score")]
        m = statistics.median(s) if s else 0
        spread = f"{(max(s) - min(s)) / m:.1%}" if len(s) > 1 else "one run"
        print(f"| {label} | {len(rs)} | {'yes' if ok(rs) else 'NO'} | {m:.1f} | {m / ref - 1:+.1%} | {spread} "
              f"| {med(rs, 'single_thread_score') or '-'} | {med(rs, 'watts') or '-'} | {med(rs, 'max_temp') or '-'} "
              f"| {', '.join(f'{p:.0f}' for r in rs for p in r.get('peaks', [])) or '-'} "
              f"| {span([x for r in rs for x in r.get('slowed', [])])} |")
    limits = {k for r in rows for k, v in (r.get("limited_by_percent") or {}).items() if v >= 50}
    if limits:
        print(f"\nUnder full load the CPU was held back by: {', '.join(sorted(limits))}")
    if waiting:
        print("\nSome temperatures are not complete yet: the log is written up to a minute late. Run this again.")
    if len({r.get("on_ac") for r in rows if "on_ac" in r}) > 1:
        print("\nWarning: some runs were on battery and some on mains power. They are not comparable.")


if __name__ == "__main__":
    main()
