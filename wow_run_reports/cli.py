"""Command line."""
import argparse
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys

from . import __version__, config, desktop, discord, install, logs, process, render, rules, service, writer

log = logging.getLogger("wrr")
MADE = re.compile(r"^(?:facts|record|report)\.json$|^report\.html$|-run-review-[a-z0-9-]*\.pdf$")


class Redact(logging.Filter):
    """Last line of defence: no webhook address in the log, whatever a message contains."""

    def filter(self, record):
        record.msg = re.sub(r"https?://\S*webhooks\S*", "[webhook]", record.getMessage(), flags=re.I)
        record.args = ()
        return True


def start_log(folder):
    """folder: where wrr.log goes, or None to write to the console only."""
    handlers = []
    if folder:
        os.makedirs(folder, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(os.path.join(folder, "wrr.log"), maxBytes=1_000_000,
                                                             backupCount=2, encoding="utf-8"))
    if sys.stderr:    # pythonw has no console
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        h.addFilter(Redact())
        log.addHandler(h)
    log.setLevel(logging.INFO)


def say(text):
    if sys.stdout:
        print(text)


def watch(settings):
    lock = service.Lock(settings["data_dir"])
    if not lock.take():
        say("The watcher is already running.")
        return 0

    def restart():
        lock.release()
        desktop.launch("watch")

    try:
        while service.Service(settings).watch(restart):
            settings = {**config.load(), "data_dir": settings["data_dir"]}
    except KeyboardInterrupt:
        pass
    except config.ConfigError as e:
        log.error("settings: %s", e)
        service.show_toast(f"The watcher stopped: {e}")
        return 1
    except OSError as e:    # without a console nobody would notice
        log.error("the watcher cannot work with its data folder: %s", service.describe(e))
        service.show_toast("The watcher stopped: its data folder cannot be read or written. Run doctor to find out more.")
        return 1
    finally:
        lock.release()
    return 0


def tray():
    """The app with the icon. It starts even when the settings are wrong, because it is also the way to fix them."""
    folder = config.data_dir()
    lock = service.Lock(folder)
    if not lock.take():
        say("Already running.")
        service.show_toast("WoW run reports is already running. Look for its icon near the clock.")
        return 0
    start_log(folder)
    log.info("version %s", __version__)
    try:
        from . import tray
        rules.prepare_own()
        tray.run(lock)
    except ImportError as e:
        log.error("%s is missing. Run: python -m pip install -r requirements.txt", e.name)
        return 1
    except Exception as e:
        log.error("the tray icon stopped: %s", service.describe(e))
        service.show_toast("WoW run reports stopped because of an unexpected error. Start it again from the Start menu.")
        return 1
    # The lock is not released here: Windows does that when the process is gone, and the installer waits for that.
    return 0


def stop(wait):
    folder = config.data_dir()
    if not wait:
        service.make_request(folder, "stop")
        return 0
    if not os.path.exists(os.path.join(folder, "watcher.lock")):    # never ran
        return 0
    lock = service.stop_watcher(folder, wait)
    if not lock:
        say("The watcher did not stop in time.")
        return 3    # the installer tells it apart from a program that is broken
    lock.release()
    return 0


def run_now(settings, args):
    if args.log or args.out or args.previous or args.rules:
        say("--log, --out, --previous and --rules are for trying things out. Add --no-post.")
        return 2
    lock = service.Lock(settings["data_dir"])
    if not lock.take():
        service.make_request(settings["data_dir"], "run-now")
        say("Asked the watcher to review the latest run. It shows up in Discord in a few minutes.")
        return 0
    if config.FROZEN:    # let the app do it, so there is an icon that shows how it goes
        lock.release()
        service.make_request(settings["data_dir"], "run-now")
        desktop.launch("tray")
        say("Started WoW run reports to review the latest run. It shows up in Discord in a few minutes.")
        return 0
    try:
        s = service.Service(settings)
        if not s.request_latest():
            return 1
        s.work_queue()
        left = s.state["queue"]
        if left and service.is_paused(settings["data_dir"]):
            say("Reports are paused. The run is in the queue.")
        else:
            say("The run is still in the queue; see data/wrr.log." if left else "Posted.")
        return 1 if left else 0
    finally:
        lock.release()


def trial(settings, args):
    """Make a report without posting it or touching the state."""
    try:
        files = args.log or logs.log_files(settings["log_dir"])
        visits = []
        for path in files:
            scan = logs.FileScan(path)
            scan.read()
            visits += scan.visits
    except OSError as e:
        say(f"The combat log could not be opened ({type(e).__name__}).")
        return 1
    found = [r for r in logs.group_runs(visits, settings["outside_minutes"] * 60, settings["stale_minutes"] * 60) if not r.raid]
    if not found:
        say("No dungeon run was found.")
        return 1
    out = os.path.abspath(args.out or os.path.join(config.HOME, "out"))
    os.makedirs(out, exist_ok=True)
    for name in os.listdir(out):
        if MADE.search(name):
            os.remove(os.path.join(out, name))
    try:
        say(service.make_report(found[-1], out, args.previous or "", settings,
                                rules_folder=args.rules))
    except (writer.WriterError, render.RenderError) as e:
        say(f"Failed: {e}. What was made so far is in {out}")
        return 1
    return 0


def check_rules():
    files, problems = rules.load()
    for name, found in files.items():
        loose = sum(r["status"] == "unconfirmed" for r in found)
        say(f"{name}: {len(found)} rules, {loose} of them unconfirmed")
    for p in problems:
        say(f"PROBLEM {p}")
    if not files:
        say("There are no rules files.")
    if config.FROZEN:
        say(f"Your own rules folder: {rules.OWN}")
    return 1 if problems else 0


def checks(settings):
    """Yields (True, False or None for a remark, text)."""
    path = writer.find_claude(settings["claude_path"])
    yield (True, "Claude Code found") if path else \
        (False, "Claude Code was not found. Install it from https://claude.com/claude-code and sign in.")
    if path:
        start, json_safe = writer.command(path)
        try:
            status = json.loads(process.run(start + ["auth", "status"], 60)[1].decode("utf-8", "replace"))
        except (OSError, ValueError, subprocess.SubprocessError):
            status = {}
        if not isinstance(status, dict):
            status = {}
        until = f", sign-in good until {str(status['loginExpiresAt'])[:10]}" if status.get("loginExpiresAt") else ""
        yield (True, "Claude Code is signed in" + until) if status.get("loggedIn") else \
            (False, "Claude Code is not signed in. Open a terminal and run: claude auth login")
        if not json_safe:
            yield None, "claude.cmd is in use. The native installer (claude.exe) is more reliable."
    yield (True, "Browser for the PDF found") if render.find_browser(settings["browser_path"]) else \
        (False, "Microsoft Edge was not found. Install it, or set browser_path in config.json.")
    try:
        yield True, f"Log folder found, {len(logs.log_files(settings['log_dir']))} combat logs in it"
    except OSError:
        yield False, "The log folder cannot be opened. Check it in Settings."
    yield (True, "Discord webhook is set") if settings["discord_webhook_url"] else \
        (False, "There is no Discord webhook yet. Fill it in under Settings.")
    problems = rules.load()[1]
    yield (False, f"{len(problems)} problems in the rules files. Run: check-rules") if problems else \
        (True, "Rules files read without problems")


def line(ok, text): return f"{'note   ' if ok is None else 'ok     ' if ok else 'PROBLEM'} {text}"


def doctor(settings, test_post):
    found = [(True, f"WoW run reports {__version__}, Python {sys.version.split()[0]}"), *checks(settings)]
    lock = service.Lock(settings["data_dir"])
    running = not lock.take()
    lock.release()
    found.append((None, f"The watcher is {'running' if running else 'not running'}."))
    if test_post and settings["discord_webhook_url"]:
        try:
            discord.post(settings["discord_webhook_url"], "Test message from the run review watcher.")
            found.append((True, "Test message posted"))
        except discord.DiscordError as e:
            found.append((False, str(e)))
    for ok, text in found:
        say(line(ok, text))
    return 1 if any(ok is False for ok, _ in found) else 0


def set_up(answers_file, result_file):
    return install.run(answers_file, result_file, lambda: [line(*c) for c in checks(config.load())])


def main(argv=None):
    desktop.prepare()
    if argv is None:
        argv = sys.argv[1:]
        if not argv and config.FROZEN and os.path.basename(sys.executable).lower() == desktop.APP.lower():    # a double click
            argv = ["tray"]
    parser = argparse.ArgumentParser(prog="wrr", description="Dungeon run reviews from World of Warcraft combat logs.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")
    sub.add_parser("tray", help="wait for finished runs and post their reviews, with an icon near the clock")
    sub.add_parser("watch", help="the same without an icon")
    now = sub.add_parser("run-now", help="review the latest run right away")
    now.add_argument("--no-post", action="store_true", help="only make the files, post nothing, change no state")
    now.add_argument("--log", nargs="+", metavar="FILE", help="use these combat logs instead of the log folder")
    now.add_argument("--out", metavar="DIR", help="where to put the files (default: out)")
    now.add_argument("--previous", metavar="FILE", help="a record.json of an earlier run to compare with")
    now.add_argument("--rules", metavar="DIR", help="use another folder of rules files")
    doc = sub.add_parser("doctor", help="check that everything is in place")
    doc.add_argument("--test-post", action="store_true", help="also post a test message to Discord")
    sub.add_parser("check-rules", help="look for mistakes in the rules files")
    window = sub.add_parser("settings", help="open the settings window")
    window.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    window.add_argument("--tell", default="", help=argparse.SUPPRESS)
    end = sub.add_parser("stop", help="stop the watcher")
    end.add_argument("--wait", type=int, metavar="SECONDS", default=0, help="wait until it has stopped, at most this long")
    setup = sub.add_parser("setup")    # for the installer, see install.py
    setup.add_argument("answers")
    setup.add_argument("result")
    args = parser.parse_args(argv)
    if args.command == "check-rules":
        return check_rules()
    if args.command == "tray":
        return tray()
    if args.command == "stop":
        return stop(args.wait)
    if args.command == "settings":
        from . import settings
        settings.window(args.smoke, args.tell)
        return 0
    if args.command == "setup":
        return set_up(args.answers, args.result)
    try:
        settings = config.load()
    except config.ConfigError as e:
        say(f"PROBLEM {e}")
        if not sys.stdout:    # started by a shortcut: nobody sees the line above
            service.show_toast(f"config.json has a problem: {e}")
        return 1
    if args.command == "doctor":
        return doctor(settings, args.test_post)
    if args.command == "run-now" and args.no_post:
        start_log(None)
        return trial(settings, args)
    start_log(settings["data_dir"])
    return watch(settings) if args.command == "watch" else run_now(settings, args)
