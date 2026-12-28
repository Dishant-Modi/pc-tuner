"""Final CPU stability test: all cores, then every core alone. About 25 minutes; keeps the PC awake.

  python long_test.py --label "core/cache -65 mV" --ts-log "<ThrottleStop log folder>"

Stops at the first failure. Run it in the background and leave the PC alone meanwhile.
"""
import argparse
import ctypes
import os
import subprocess
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help="the setting under test, as used in the short tests")
    ap.add_argument("--ts-log")
    ap.add_argument("--all-seconds", type=int, default=600)
    ap.add_argument("--core-seconds", type=int, default=20, help="per logical processor")
    a = ap.parse_args()
    if os.name == "nt":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # no sleep until this program ends
    log = ["--ts-log", a.ts_log] if a.ts_log else []
    for args in (["--seconds", str(a.all_seconds), *log], ["--mode", "percore", "--seconds", str(a.core_seconds)]):
        code = subprocess.call([sys.executable, "-B", str(Path(__file__).with_name("bench.py")), "cpu",
                                "--label", a.label + ", long", *args])
        if code:
            sys.exit(code)
    print("Both long tests passed.")


if __name__ == "__main__":
    main()
