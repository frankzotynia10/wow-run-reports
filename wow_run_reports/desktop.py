"""The few things that only Windows can do. Kept thin, because most tests run without Windows."""
import os
import subprocess
import sys

from . import config, process

WINDOWS = sys.platform == "win32"
APP = "WoWRunReports.exe"    # wrr.exe next to it is the same program with a console window
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "WoWRunReports"    # installer/setup.iss removes this value again


def prepare():
    """Call once at the start."""
    if WINDOWS and config.FROZEN:
        import ctypes
        # PyInstaller points the DLL search at its own folder and other programs we start would inherit that.
        ctypes.windll.kernel32.SetDllDirectoryW(None)


def command(*arguments):
    """The command line that starts this program with these arguments."""
    if config.FROZEN:
        return [os.path.join(os.path.dirname(sys.executable), APP), *arguments]
    python = sys.executable
    quiet = os.path.join(os.path.dirname(python), "pythonw.exe")
    if os.path.isfile(quiet):
        python = quiet
    return [python, os.path.join(config.ROOT, "wrr.py"), *arguments]


def launch(*arguments):
    return subprocess.Popen(command(*arguments), cwd=config.HOME if os.path.isdir(config.HOME) else None,
                            creationflags=process.NO_WINDOW)


def open_path(path):
    """Opens a file, folder or web page in its usual program."""
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", path])


# Starting at sign-in belongs to the installed app. A copy that runs from source must not take its place.

def starts_at_sign_in():
    if not WINDOWS or not config.FROZEN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
        return True
    except FileNotFoundError:
        return False


def start_at_sign_in(on):
    if not WINDOWS or not config.FROZEN:
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command("tray")))
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass
