"""Compares real combat logs with numbers checked by hand. Run: python tests/acceptance.py

The logs and expected.json are private and live outside the repository, in ~/wow-logs or $WRR_LOGS.
expected.json: {"<log file>": [{"cut_after": "HH:MM:SS" or null, "facts": {"<fact id>": number or text},
"shares": {"<fact id>": percent}, "attempts": {"<boss key>": [["Wipe", seconds], ...]}}]}
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wow_run_reports import facts, logs

FOLDER = os.environ.get("WRR_LOGS") or os.path.expanduser("~/wow-logs")


def load(path, cut):
    """The facts of the last run in a log, leaving out everything after a wall clock time."""
    folder = tempfile.mkdtemp()
    try:
        if cut:
            copy = os.path.join(folder, os.path.basename(path))
            with open(path, "rb") as src, open(copy, "wb") as dst:
                for line in src:
                    if line.split(b"  ")[0].split(b" ")[1][:8].decode() > cut:
                        break
                    dst.write(line)
            path = copy
        scan = logs.FileScan(path)
        scan.read()
        return facts.compute(logs.group_runs(scan.visits, 600, 1800)[-1])
    finally:
        shutil.rmtree(folder)


def main():
    try:
        with open(os.path.join(FOLDER, "expected.json"), encoding="utf-8") as f:
            expected = json.load(f)
    except FileNotFoundError:
        print("SKIPPED: no real logs on this computer, nothing was compared")
        return 0
    checked = wrong = skipped = 0

    def compare(what, want, got, slack=0.0):
        nonlocal checked, wrong
        checked += 1
        ok = got is not None and (abs(want - got) <= slack if isinstance(want, (int, float)) else want == got)
        if not ok:
            wrong += 1
            print(f"  WRONG {what}: expected {want}, got {got}")

    for name, cases in expected.items():
        path = os.path.join(FOLDER, name)
        if not os.path.exists(path):
            skipped += 1
            print(f"SKIPPED: {name} is not here")
            continue
        for case in cases:
            print(name, f"up to {case['cut_after']}" if case.get("cut_after") else "")
            data = load(path, case.get("cut_after"))
            value = lambda id: data["facts"].get(id, {}).get("num")
            for id, want in case.get("facts", {}).items():
                got = value(id) if isinstance(want, (int, float)) else data["facts"].get(id, {}).get("text")
                compare(id, want, got, 0.05 if isinstance(want, float) else 0)
            for id, want in case.get("shares", {}).items():
                compare(id, want, None if value(id) is None else value(id) * 100, 0.051)
            for boss, want in case.get("attempts", {}).items():
                got = next((b["attempts"] for b in data["bosses"] if b["key"] == boss), [])
                compare(f"{boss} results", [w[0] for w in want], [g["result"] for g in got])
                for i, (_, seconds) in enumerate(want, 1):
                    compare(f"{boss} attempt {i} length", seconds, value(f"boss.{boss}.{i}.length"), 0.06)
            if "players" in case:
                compare("players", case["players"], sorted(p["key"] for p in data["players"]))
    print(f"{checked - wrong} of {checked} checks passed" + (f", {skipped} logs skipped" if skipped else ""))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
