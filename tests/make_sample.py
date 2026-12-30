"""Writes a made-up combat log and a stand-in for Claude Code. Run: python tests/make_sample.py FOLDER

With these the installed program can make a real PDF without an account. See tests/installed.ps1.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.fixture import dungeon
from tests.test_report import good

CLAUDE = """import json, sys
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True}))
else:
    sys.stdin.read()
    print(json.dumps({"structured_output": json.loads(REPORT)}))
"""


def main(folder):
    os.makedirs(os.path.join(folder, "Logs"), exist_ok=True)
    dungeon().save(os.path.join(folder, "Logs"))
    with open(os.path.join(folder, "claude.py"), "w", encoding="utf-8") as f:
        f.write(CLAUDE.replace("REPORT", repr(json.dumps(good()))))
    # The shape of claude.cmd from npm. The program does not send it any JSON arguments.
    with open(os.path.join(folder, "claude.cmd"), "w", encoding="utf-8", newline="\r\n") as f:
        f.write(f'@"{sys.executable}" "%~dp0claude.py" %*\n')


if __name__ == "__main__":
    main(sys.argv[1])
