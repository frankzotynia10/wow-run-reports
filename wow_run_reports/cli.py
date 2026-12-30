"""Command line."""
import argparse
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys

from . import config, discord, logs, process, render, rules, service, writer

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
        subprocess.Popen([sys.executable, os.path.join(config.ROOT, "wrr.py"), "watch"], cwd=config.ROOT,
                         creationflags=process.NO_WINDOW)

    try:
        service.Service(settings).watch(restart)
    except KeyboardInterrupt:
        pass
    except OSError as e:    # without a console nobody would notice
        log.error("the watcher cannot work with its data folder: %s", service.describe(e))
        service.show_toast("The watcher stopped: its data folder cannot be read or written. Run doctor, then install.ps1.")
        return 1
    finally:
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
    try:
        s = service.Service(settings)
        if not s.request_latest():
            return 1
        s.work_queue()
        left = s.state["queue"]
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
    out = os.path.abspath(args.out or os.path.join(config.ROOT, "out"))
    os.makedirs(out, exist_ok=True)
    for name in os.listdir(out):
        if MADE.search(name):
            os.remove(os.path.join(out, name))
    try:
        say(service.make_report(found[-1], out, args.previous or "", settings,
                                rules_folder=args.rules or rules.FOLDER))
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
    return 1 if problems else 0


def doctor(settings, test_post):
    bad = 0

    def check(ok, good, wrong):
        nonlocal bad
        bad += not ok
        say(f"{'ok     ' if ok else 'PROBLEM'} {good if ok else wrong}")

    check(True, f"Python {sys.version.split()[0]}", "")
    path = writer.find_claude(settings["claude_path"])
    check(path, "Claude Code found", "Claude Code was not found. Install it, or set claude_path in config.json.")
    if path:
        start, json_safe = writer.command(path)
        try:
            status = json.loads(process.run(start + ["auth", "status"], 60)[1].decode("utf-8", "replace"))
        except (OSError, ValueError, subprocess.SubprocessError):
            status = {}
        until = f", sign-in good until {str(status['loginExpiresAt'])[:10]}" if status.get("loginExpiresAt") else ""
        check(status.get("loggedIn"), "Claude Code is signed in" + until, "Claude Code is not signed in. Run: claude auth login")
        if not json_safe:
            say("note    claude.cmd is in use. The native installer (claude.exe) is more reliable.")
    check(render.find_browser(settings["browser_path"]), "Browser for the PDF found",
          "Microsoft Edge was not found. Set browser_path in config.json.")
    try:
        n = len(logs.log_files(settings["log_dir"]))
        check(True, f"Log folder found, {n} combat logs in it", "")
    except OSError:
        check(False, "", "The log folder in config.json cannot be opened.")
    check(settings["discord_webhook_url"], "Discord webhook is set", "discord_webhook_url in config.json is empty.")
    problems = rules.load()[1]
    check(not problems, "Rules files read without problems", f"{len(problems)} problems in the rules files. Run: check-rules")
    lock = service.Lock(settings["data_dir"])
    running = not lock.take()
    lock.release()
    say(f"note    The watcher is {'running' if running else 'not running'}.")
    if test_post and settings["discord_webhook_url"]:
        try:
            discord.post(settings["discord_webhook_url"], "Test message from the run review watcher.")
            check(True, "Test message posted", "")
        except discord.DiscordError as e:
            check(False, "", str(e))
    return 1 if bad else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wrr.py", description="Dungeon run reviews from World of Warcraft combat logs.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("watch", help="wait for finished runs and post their reviews (what the startup shortcut runs)")
    now = sub.add_parser("run-now", help="review the latest run right away")
    now.add_argument("--no-post", action="store_true", help="only make the files, post nothing, change no state")
    now.add_argument("--log", nargs="+", metavar="FILE", help="use these combat logs instead of the log folder")
    now.add_argument("--out", metavar="DIR", help="where to put the files (default: out)")
    now.add_argument("--previous", metavar="FILE", help="a record.json of an earlier run to compare with")
    now.add_argument("--rules", metavar="DIR", help="use another folder of rules files")
    doc = sub.add_parser("doctor", help="check that everything is in place")
    doc.add_argument("--test-post", action="store_true", help="also post a test message to Discord")
    sub.add_parser("check-rules", help="look for mistakes in the rules files")
    sub.add_parser("stop", help="stop the watcher")
    args = parser.parse_args(argv)
    if args.command == "check-rules":
        return check_rules()
    try:
        settings = config.load()
    except config.ConfigError as e:
        say(f"PROBLEM {e}")
        if not sys.stdout:    # started by a shortcut: nobody sees the line above
            service.show_toast(f"config.json has a problem: {e}")
        return 1
    if args.command == "stop":
        service.make_request(settings["data_dir"], "stop")
        return 0
    if args.command == "doctor":
        return doctor(settings, args.test_post)
    if args.command == "run-now" and args.no_post:
        start_log(None)
        return trial(settings, args)
    start_log(settings["data_dir"])
    return watch(settings) if args.command == "watch" else run_now(settings, args)
