import os
import subprocess
import sys
import tempfile
import time
import unittest

from wow_run_reports import process

# Starts a child that keeps the output open and writes its id to a file.
PARENT = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(str(child.pid))
print("done", flush=True)
time.sleep(float(sys.argv[2]))
"""


class Process(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = os.path.join(tmp.name, "child")

    def alive(self):
        with open(self.file) as f:
            pid = int(f.read())
        try:
            with open(f"/proc/{pid}/stat") as f:
                return pid if f.read().split(")")[-1].split()[0] != "Z" else 0
        except FileNotFoundError:
            return 0

    def test_input_and_output(self):
        code, out, err = process.run([sys.executable, "-c", "import sys; print(input()); sys.exit(3)"], 30, b"hello")
        self.assertEqual((code, out.strip(), err), (3, b"hello", b""))

    def test_a_child_left_behind_does_not_block(self):
        start = time.time()
        out = process.run([sys.executable, "-c", PARENT, self.file, "0"], 30)[1]
        self.assertEqual(out.strip(), b"done")
        self.assertLess(time.time() - start, 20)
        if sys.platform == "linux" and self.alive():
            os.kill(self.alive(), 9)

    def test_too_slow_ends_the_children_too(self):
        start = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            process.run([sys.executable, "-c", PARENT, self.file, "60"], 3)
        self.assertLess(time.time() - start, 30)
        if sys.platform == "linux":
            time.sleep(0.5)
            self.assertFalse(self.alive())
