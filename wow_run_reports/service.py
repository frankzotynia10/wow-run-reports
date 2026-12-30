"""The watcher: finds finished runs, keeps the queue, makes and posts reports, handles failures."""
import json
import logging
import os
import shutil
import subprocess
import sys
import time

from . import discord, facts, history, logs, process, render, rules, writer

log = logging.getLogger("wrr")
RETRY = (60, 300, 900)                 # waits before the group is told
RETRY_LATER = (3600, 7200, 14400, 28800, 86400)
POLL = 15                              # seconds between looks at the log folder
DAY = 86400


class LogGone(Exception):
    """The combat log of a run was deleted before its facts were worked out."""


class Service:
    def __init__(self, config, now=time.time, post=discord.post, ask=writer.ask_claude, make_pdf=render.pdf, toast=None,
                 rules_folder=rules.FOLDER, sleep=time.sleep):
        self.sleep = sleep
        self.config, self.now, self.post, self.ask = config, now, post, ask
        self.make_pdf, self.toast, self.rules_folder = make_pdf, toast or show_toast, rules_folder
        self.dir = config["data_dir"]
        self.outside, self.stale = config["outside_minutes"] * 60, config["stale_minutes"] * 60
        self.scans = {}
        self.folder_missing = False
        self.state_file = os.path.join(self.dir, "state.json")
        self.state = self._load_state()
        self._sweep()

    # state: since = everything that ended before this has been handled
    #        reviewed = run id -> boss pulls in it when its review was posted

    def _read_state(self):
        for wait in (1, 5, 15, 30, None):
            try:
                with open(self.state_file, "rb") as f:
                    return f.read()
            except FileNotFoundError:
                return None
            except OSError:    # a virus scanner or backup can hold the file for a moment
                if wait is None:
                    raise
                self.sleep(wait)

    def _load_state(self):
        data = self._read_state()
        if data is None:
            log.info("first start: runs that are already over are left alone")
        else:
            try:
                state = json.loads(data)
                if isinstance(state["since"], (int, float)) and isinstance(state["queue"], list):
                    return {"reviewed": {}, **state}
            except (ValueError, KeyError, TypeError):
                pass
            log.error("state.json is damaged; starting again from now")
            try:
                os.replace(self.state_file, self.state_file + ".bad")
            except OSError as e:
                log.warning("the damaged file could not be kept (%s)", type(e).__name__)
        self.state = {"since": self.now(), "queue": [], "reviewed": {}}
        self.save()
        return self.state

    def save(self): history.write_json(self.state_file, self.state)

    def _sweep(self):
        """Work folders that could not be deleted earlier, because a program still had a file in them open."""
        folder, keep = os.path.join(self.dir, "work"), {q["id"] for q in self.state["queue"]}
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            if name not in keep:
                shutil.rmtree(os.path.join(folder, name), ignore_errors=True)

    # finding runs

    def runs(self, everything=False):
        folder = self.config["log_dir"]
        try:
            paths = logs.log_files(folder)
            self.folder_missing = False
        except OSError:
            if not self.folder_missing:
                log.warning("the log folder cannot be opened; will keep looking")
            self.folder_missing = True
            return []
        visits = []
        for i, path in enumerate(paths):
            try:
                old = os.stat(path).st_mtime < self.state["since"] - DAY
                if old and not everything and path not in self.scans and i < len(paths) - 1:
                    continue
                scan = self.scans.setdefault(path, logs.FileScan(path))
                scan.read()
                visits += scan.visits
            except OSError as e:
                log.warning("could not read a log file (%s)", type(e).__name__)
        return logs.group_runs(visits, self.outside, self.stale)

    def check_logs(self):
        for run in self.runs():
            if run.end <= self.state["since"]:
                continue
            if not run.finished(self.now(), self.outside, self.stale):
                break    # later runs wait their turn, so 'since' never jumps over this one
            if run.raid:
                log.info("skipped a raid in %s", run.name)
            elif not run.encounters:
                log.info("skipped a visit to %s without a boss pull", run.name)
            elif self.state["reviewed"].get(run.id, -1) >= run.encounters:
                # Reviewed by hand, or the log was silent for so long that the run seemed over and only
                # the way out came after that. A new boss pull does make a new review of the whole run.
                log.info("run %s was already reviewed", run.id)
            else:
                self.enqueue(run)
            self.state["since"] = run.end
            self.save()

    def enqueue(self, run, by_hand=False):
        entry = next((q for q in self.state["queue"] if q["id"] == run.id), None)
        if entry and entry["encounters"] >= run.encounters and not entry.get("posted"):
            if by_hand:
                entry["next_try"] = 0
            return
        if entry:
            self.state["queue"].remove(entry)
        shutil.rmtree(self._work(run.id), ignore_errors=True)
        self.state["queue"].append({"id": run.id, "name": run.name, "encounters": run.encounters, "visits": run.to_dict(),
                                    "tries": 0, "next_try": 0, "told": False, "posted": False})
        log.info("queued run %s (%s)", run.id, run.name)

    def request_latest(self):
        """The button. Returns False if there is nothing to review."""
        run = next((r for r in reversed(self.runs(everything=True)) if not r.raid), None)
        if not run:
            log.info("run-now: no dungeon run found")
            self.toast("No dungeon run was found in the combat logs.")
            return False
        self.enqueue(run, by_hand=True)
        self.save()
        return True

    # making and posting reports

    def _work(self, id): return os.path.join(self.dir, "work", id)

    def work_queue(self):
        for entry in list(self.state["queue"]):
            if entry["next_try"] <= self.now():
                self._try(entry)

    def _try(self, entry):
        try:
            self._make(entry)
            self._send(entry)
        except discord.DiscordError as e:
            self._failed(entry, str(e), discord_down=e.unreachable, wait=e.retry_after)
        except (writer.WriterError, render.RenderError) as e:
            self._failed(entry, str(e))
        except LogGone:
            self._drop(entry)
        except Exception as e:
            log.error("run %s: unexpected error: %s", entry["id"], describe(e))
            self._failed(entry, "something unexpected went wrong; the details are in the program's log")

    def _make(self, entry):
        work = self._work(entry["id"])
        make_report(logs.Run.from_dict(entry["visits"]), work, history.path(self.dir, entry["visits"][0]["instance"]),
                    self.config, self.ask, self.make_pdf, self.rules_folder)

    def _send(self, entry):
        work = self._work(entry["id"])
        if not entry["posted"]:
            with open(os.path.join(work, "facts.json"), encoding="utf-8") as f:
                data = json.load(f)
            self.post(self.config["discord_webhook_url"], message(data), os.path.join(work, pdf_name(data)))
            entry["posted"] = True
            self.state["reviewed"][entry["id"]] = entry["encounters"]
            self.state["reviewed"] = dict(list(self.state["reviewed"].items())[-20:])
            self.save()    # from here on a restart must not post it again
            log.info("posted the review of run %s", entry["id"])
        with open(os.path.join(work, "record.json"), encoding="utf-8") as f:
            record = json.load(f)
        history.write_json(history.path(self.dir, entry["visits"][0]["instance"]), record)
        self.state["queue"].remove(entry)
        self.save()
        shutil.rmtree(work, ignore_errors=True)

    def _failed(self, entry, reason, discord_down=False, wait=0):
        entry["tries"] += 1
        n = entry["tries"]
        delay = RETRY[n - 1] if n <= len(RETRY) else 900 if discord_down else \
            RETRY_LATER[min(n - len(RETRY) - 1, len(RETRY_LATER) - 1)]
        entry["next_try"] = self.now() + max(delay, wait)
        log.warning("run %s, try %d failed: %s", entry["id"], n, reason)
        if n > len(RETRY) and not entry["told"]:
            text = f"The run review for {plain(entry['name'])} is late: {reason}. It is saved and I will keep trying."
            if discord_down:
                self.toast(text)
                entry["told"] = True
            else:
                try:
                    self.post(self.config["discord_webhook_url"], text)
                except discord.DiscordError as e:
                    log.warning("the comment could not be posted either: %s", e)
                    self.toast(text)
                entry["told"] = True
        self.save()

    def _drop(self, entry):
        log.error("run %s: its combat log is gone; dropped", entry["id"])
        text = f"There will be no review of {plain(entry['name'])}: its combat log was deleted before the review was made."
        self.state["queue"].remove(entry)
        self.save()
        shutil.rmtree(self._work(entry["id"]), ignore_errors=True)
        try:
            self.post(self.config["discord_webhook_url"], text)
        except discord.DiscordError as e:
            log.warning("the comment could not be posted: %s", e)
            self.toast(text)

    # the loop

    def watch(self, restart=None):
        next_look = 0
        code = seen = code_stamp()
        clear_request(self.dir, "stop")
        log.info("watching for finished runs")
        while True:
            if clear_request(self.dir, "stop"):
                log.info("stopped")
                return
            by_hand = clear_request(self.dir, "run-now")
            if by_hand or self.now() >= next_look:
                try:
                    if by_hand:
                        self.request_latest()
                    self.check_logs()
                    self.work_queue()
                except Exception as e:    # a full disk or a locked file must not end the watcher
                    log.error("unexpected error: %s", describe(e))
                next_look = self.now() + POLL
                # Seen twice and a minute old, so an update that is still being written is left to finish.
                before, seen = seen, code_stamp()
                if code is None:
                    code = seen
                if restart and seen and seen == before != code and self.now() - seen > 60:
                    log.info("the program was updated; restarting")
                    restart()
                    return
            self.sleep(1)


def make_report(run, work, previous_file, config, ask=writer.ask_claude, make_pdf=render.pdf, rules_folder=rules.FOLDER):
    """Fills the work folder. Steps that finished in an earlier try are not repeated."""
    os.makedirs(work, exist_ok=True)
    file = lambda name: os.path.join(work, name)

    def read(name):
        with open(file(name), encoding="utf-8") as f:
            return json.load(f)

    all_rules, problems = rules.load(rules_folder)
    for p in problems:
        log.warning("rules: %s", p)
    if not os.path.exists(file("facts.json")):
        if any(os.path.isdir(os.path.dirname(v.file)) and not os.path.exists(v.file) for v in run.visits):
            raise LogGone
        history.write_json(file("facts.json"), facts.compute(run, lambda c, s: rules.for_spec(all_rules, c, s)))
    data = read("facts.json")
    if not data["players"]:
        raise writer.WriterError("the combat log shows no group members; advanced combat logging may be off")
    if data["unreadable_lines"]:
        log.warning("%d log lines could not be read", data["unreadable_lines"])
    if not os.path.exists(file("record.json")):
        previous = history.load(previous_file, data["run_id"])
        comparison = history.compare(data, previous)
        by_player = {p["key"]: rules.for_spec(all_rules, p["class"], p["spec"]) for p in data["players"]}
        report = writer.write(data, by_player, comparison, config, ask, log.info)
        history.write_json(file("report.json"), {"report": report, "comparison": comparison})
        history.write_json(file("record.json"), history.record(data, report, previous))
    out = file(pdf_name(data))
    if not os.path.exists(out):
        done = read("report.json")
        with open(file("report.html"), "w", encoding="utf-8") as f:
            f.write(render.html(data, done["report"], done["comparison"]))
        make_pdf(file("report.html"), out + ".tmp.pdf", config["browser_path"])
        os.replace(out + ".tmp.pdf", out)
    return out


def plain(text):
    """Log text for a Discord message: no Markdown, links or mentions."""
    return "".join(c for c in text if c.isalnum() or c in " '-,.")[:80].strip() or "the dungeon"


def pdf_name(data): return f"{facts.slug(render.title(data)) or 'run-review'}.pdf"


def message(data):
    f = data["facts"]
    return f"{plain(render.title(data))}: {f['run.bosses_killed']['text']} killed, {f['run.wipes']['text']}."


def describe(error):
    """Type and place of an error, without its text, which could hold the webhook address."""
    tb = error.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    where = f" at {os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb else ""
    return type(error).__name__ + where


def code_stamp():
    """When the program last changed, or None if a file disappears while looking, as during git pull."""
    folder = os.path.dirname(os.path.abspath(__file__))
    try:
        return max(os.stat(os.path.join(folder, n)).st_mtime for n in os.listdir(folder) if n.endswith(".py"))
    except (OSError, ValueError):
        return None


# Small request files let another process talk to the watcher.

def make_request(folder, name):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name + ".request"), "w"):
        pass


def clear_request(folder, name):
    try:
        os.remove(os.path.join(folder, name + ".request"))
        return True
    except OSError:
        return False


class Lock:
    """Held by the one process that may change the state. The system frees it if the process dies."""

    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        self.path, self.handle = os.path.join(folder, "watcher.lock"), None

    def take(self):
        handle = open(self.path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def release(self):
        if self.handle:
            self.handle.close()
            self.handle = None


TOAST = """
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
$null = $text.Item(0).AppendChild($xml.CreateTextNode('WoW run reports'))
$null = $text.Item(1).AppendChild($xml.CreateTextNode($env:WRR_TOAST))
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def show_toast(text):
    """Windows notification. The text travels in an environment variable, so it cannot run as code."""
    log.info("notification: %s", text)
    if sys.platform != "win32":
        return
    import base64
    try:
        process.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                     base64.b64encode(TOAST.encode("utf-16-le")).decode()], 30, env={**os.environ, "WRR_TOAST": text})
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("the notification could not be shown (%s)", type(e).__name__)
