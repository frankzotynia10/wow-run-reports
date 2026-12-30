"""Runs another program with a time limit that always holds."""
import os
import signal
import subprocess
import sys
import tempfile
import time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOOK = 0.5    # seconds between looks at interrupted()


class Interrupted(BaseException):
    """The watcher was told to stop. Not an Exception, so no error handling takes it for a failed report."""


def interrupted():
    """The watcher puts its own check here while it runs."""
    return False


def run(args, timeout, text=b"", cwd=None, env=None):
    """Returns (exit code, stdout, stderr). Raises OSError, subprocess.TimeoutExpired or Interrupted.

    Output goes to files, not pipes: a child that is left behind keeps a pipe open, and reading it would never end.
    """
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        given.write(text)
        given.seek(0)
        process = subprocess.Popen(args, stdin=given, stdout=out, stderr=err, cwd=cwd, env=env, creationflags=NO_WINDOW,
                                   start_new_session=sys.platform != "win32")
        try:
            end = time.monotonic() + timeout
            while True:
                try:
                    code = process.wait(max(0, min(LOOK, end - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if interrupted():
                        raise Interrupted from None
                    if time.monotonic() >= end:
                        raise
        except BaseException:
            stop(process)
            raise
        out.seek(0)
        err.seek(0)
        return code, out.read(), err.read()


def stop(process):
    """Ends a program and everything it started. Never waits for long."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, creationflags=NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
        process.wait(10)
    except (OSError, subprocess.SubprocessError):
        pass
