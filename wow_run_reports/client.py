"""The tray app when the reviews are made on a server (see server.py and docs/server.md).

It then does two things: it copies new combat logs to the server, and it shows how the server is doing. Both go over ssh,
with the key of the user. Nothing here reads a log or asks Claude.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time

from . import history, logs, process, service

log = logging.getLogger("wrr")
TARGET = re.compile(r"([A-Za-z0-9_][\w.-]*@[A-Za-z0-9][\w.-]*):(/[\w./-]*)", re.A)    # user@server:/folder, safe to put in a command
BAD_TARGET = "server must look like user@server:/folder, with only letters, digits, dots, dashes and underscores"
STATUS = "wrr-status.json"    # the server writes this next to the logs, see server.py
POLL = 30                     # seconds between looks
QUIET = 120                   # seconds a log must have been left alone before it is copied
RECENT = 3 * 86400            # older logs are never copied, so the first start doesn't send the whole history
STALE = 180                   # seconds without a sign of life before the app on the server counts as not running
COPY, ASK = 1800, 40          # time limits for a copy and for a question to the server
OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]
NO_SSH = "ssh was not found on this PC. It comes with Windows 10 and 11: Settings > Optional features > OpenSSH Client."


def parse_target(text):
    """(login, folder). Raises ValueError with a text that is safe to print."""
    m = TARGET.fullmatch(text.strip())
    if not m:
        raise ValueError(BAD_TARGET)
    return m[1], m[2].rstrip("/") or "/"


class Client:
    """Stands in for service.Service in the tray app: the same watch(), stopping, trouble and state."""

    def __init__(self, config, toast=None, gate=None, now=time.time, run=process.run, sleep=time.sleep, find=shutil.which):
        self.config, self.toast, self.now, self.run, self.sleep, self.find = config, toast or (lambda text: None), now, run, sleep, find
        self.dir = config["data_dir"]
        self.login, self.folder = parse_target(config["server"])
        self.stopping = threading.Event()
        self.trouble, self.folder_missing, self.bot = "", False, None
        self.state = {"queue": []}
        self.sent_file = os.path.join(self.dir, "sent.json")
        self.link = ("warning", "connecting to the server")    # "connected", "warning" or "offline", and what to show
        self.last = "Last copy: none yet"
        self.server_last = ""
        self.copy_trouble = ""
        self.next_look = 0

    # copying

    def _sent(self):
        try:
            found = history.read_json(self.sent_file)
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _ssh(self, command):
        """Returns (exit code, output). Raises OSError if ssh can't be started, subprocess.TimeoutExpired if it hangs."""
        code, out, _ = self.run(["ssh", *OPTIONS, self.login, command], ASK)
        return code, out.decode("utf-8", "replace")

    def copy(self, everything=False):
        """Copies the logs that changed since they were last copied. Returns how many. Sets copy_trouble.

        A log that is still being written waits, unless everything is asked for. It is copied under another name and
        renamed when it is complete, so the server never reads half a file.
        """
        try:
            paths = logs.log_files(self.config["log_dir"])
            self.folder_missing = False
        except OSError:
            self.folder_missing = True
            return 0
        sent, known, copied = self._sent(), {}, 0
        self.copy_trouble = ""
        for path in paths:
            name = os.path.basename(path)
            try:
                found = os.stat(path)
            except OSError:
                continue
            if self.now() - found.st_mtime > RECENT:
                continue
            mark = f"{found.st_size}|{found.st_mtime_ns}"
            known[name] = sent.get(name)
            if sent.get(name) == mark or self.copy_trouble:
                continue
            if not everything and self.now() - found.st_mtime < QUIET:
                continue
            part = f"{self.folder}/{name}.part"
            try:
                code = self.run(["scp", "-q", "-p", *OPTIONS, path, f"{self.login}:{part}"], COPY)[0]
                if code == 0:
                    code = self._ssh(f"mv -f '{part}' '{self.folder}/{name}'")[0]
            except OSError:
                code = -1
            except subprocess.TimeoutExpired:
                code = -2
            if code:
                self.copy_trouble = f"{name} could not be copied to the server"
                log.warning("%s (%s); it is tried again", self.copy_trouble,
                            {-1: "scp could not be started", -2: "it took too long"}.get(code, f"exit code {code}"))
                continue    # the server is probably away: the others wait as well
            known[name] = mark
            copied += 1
            self.last = f"Last copy: {name}, {time.strftime('%b %d %H:%M', time.localtime(self.now()))}"
            log.info("copied %s to the server (%d MB)", name, found.st_size // 1_000_000)
        history.write_json(self.sent_file, {k: v for k, v in known.items() if v})
        return copied

    # how the server is doing

    def ask_server(self):
        """Sets link from what the server says about itself."""
        if not self.find("ssh"):
            self.link = ("offline", NO_SSH)
            return
        try:
            code, out = self._ssh(f"date +%s; cat '{self.folder}/{STATUS}'")
        except (OSError, subprocess.TimeoutExpired):
            code, out = 255, ""
        clock, _, text = out.partition("\n")
        if code == 255 or not clock.strip().isdigit():    # 255 is ssh's own code for "no connection"
            self.link = ("offline", "can't reach the server")
            return
        try:
            said = json.loads(text)
            at, state = float(said["at"]), str(said["state"])
            headline, self.server_last = _line(said["headline"]), _line(said.get("last", ""))
        except (ValueError, KeyError, TypeError):
            self.link = ("warning", "the server is reachable, but the app on it isn't running")
            return
        if int(clock) - at > STALE:
            self.link = ("warning", "the app on the server has stopped")
        elif state == "problem":
            self.link = ("warning", f"the server says: {headline}")
        elif self.copy_trouble:
            self.link = ("warning", self.copy_trouble)
        else:
            self.link = ("connected", f"connected, the server is {headline}")

    def look(self, everything=False):
        if not service.is_paused(self.dir) or everything:
            if self.find("scp") and self.find("ssh"):
                self.copy(everything)
        self.ask_server()

    # the loop, like service.Service.watch()

    def stop_wanted(self):
        return self.stopping.is_set() or os.path.exists(service.request_file(self.dir, "stop"))

    def watch(self, restart=None):
        service.clear_request(self.dir, "stop")
        service.clear_request(self.dir, "reload")
        log.info("copying combat logs to the server and watching how it is doing")
        try:
            while True:
                if self.stop_wanted():
                    log.info("stopped")
                    return False
                if service.clear_request(self.dir, "reload"):
                    log.info("reading the settings again")
                    return True
                by_hand = service.clear_request(self.dir, "run-now")
                if by_hand or self.now() >= self.next_look:
                    try:
                        self.look(by_hand)
                        self.trouble = ""
                    except Exception as e:
                        self.trouble = service.describe(e)
                        log.error("unexpected error: %s", self.trouble)
                    self.next_look = self.now() + POLL
                self.sleep(1)
        finally:
            service.clear_request(self.dir, "stop")


def _line(text): return " ".join(str(text).split())[:100]


def write_status(folder, now, view, version):
    """On the server: what the tray app on the gaming PC asks for. It sits next to the logs, where ssh can read it."""
    history.write_json(os.path.join(folder, STATUS), {"at": now, "version": version, "state": view.state, "headline": view.headline,
                                                      "last": view.last, "bot": view.bot}, indent=0)
