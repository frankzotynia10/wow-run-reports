"""Makes a copy of the source that can test the program's own updates. Run: python tests/older.py FOLDER

The copy is an older version, looks for releases on this computer and installs a newer one without a click. The real
program can only look on GitHub and has no setting to change that, so it takes a build of its own. See installed.ps1.
"""
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION, PORT = "0.0.1", 8765
START = f'''
from wow_run_reports import tray, update

update.LATEST = "http://127.0.0.1:{PORT}/latest.json"
update.DOWNLOADS = "http://127.0.0.1:{PORT}/"
check = tray.Controller.check_update


def check_and_install(self, by_hand=False):
    done = check(self, by_hand)
    if self._available():
        self.update_clicked()    # what the menu does
    return done


tray.Controller.check_update = check_and_install
'''


def change(file, old, new):
    with open(file, encoding="utf-8") as f:
        text = f.read()
    changed = re.sub(old, lambda m: new, text, count=1, flags=re.M)
    if changed == text:
        raise SystemExit(f"nothing to change in {file}")
    with open(file, "w", encoding="utf-8") as f:
        f.write(changed)


def main(folder):
    for name in ("wow_run_reports", "rules", "installer"):
        shutil.copytree(os.path.join(ROOT, name), os.path.join(folder, name), ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(ROOT, "wrr.py"), folder)
    change(os.path.join(folder, "wow_run_reports", "__init__.py"), r'^__version__ = "[\d.]+"', f'__version__ = "{VERSION}"')
    change(os.path.join(folder, "wrr.py"), r"^if __name__", START + "\nif __name__")


if __name__ == "__main__":
    main(sys.argv[1])
