"""The watcher: finds finished runs, keeps the queue, makes and posts reports, handles failures."""
import functools
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time

from . import details, discord, facts, history, logs, process, render, rules, trends, writer

log = logging.getLogger("wrr")
RETRY = (60, 300, 900)                 # waits before the group is told
RETRY_LATER = (3600, 7200, 14400, 28800, 86400)
POLL = 15                              # seconds between looks at the log folder
LOOKS, LOOKING = 4, 2700               # tries and seconds to find a report that the bot may have posted, before the webhook posts it
DAY = 86400
HISTORY_AGAIN = (300, 900, 3600)       # waits after the database could not be reached
LOGIN_AGAIN = {"missing": "To use your Claude login again, reinstall Claude Code.",
               "signedout": "To use your Claude login again, open a terminal and run: claude auth login",
               "used": "Reviews go back to your Claude login once the limit resets."}


class LogGone(Exception):
    """The combat log of a run was deleted before its facts were worked out."""


class CutShort(Exception):
    """A review asked for in Discord makes way for the report of a run."""


class Gate:
    """Lets another thread keep new reports from starting, without a gap in which one could slip through."""

    def __init__(self):
        self._lock, self._held = threading.Lock(), False
        self.current = None    # the queue entry that is being worked on

    def enter(self, entry):
        with self._lock:
            if self._held:
                return False
            self.current = entry
            return True

    def leave(self):
        self.current = None

    def free(self):
        """May something that can wait, such as a question to the bot, run now? It has to stop when this becomes False."""
        return not self._held and self.current is None

    def hold(self, on):
        """After hold(True), once current is None it stays None."""
        with self._lock:
            self._held = on


class Service:
    def __init__(self, config, now=time.time, post=discord.post, ask=None, make_pdf=render.pdf, toast=None,
                 rules_folder=None, sleep=time.sleep, gate=None, archive=None):
        """ask: stands in for writer.Claude in tests. archive: stands in for the history of all runs."""
        self.sleep = sleep
        self.gate = gate or Gate()
        self.stopping = threading.Event()    # for a thread in this process; other processes use stop.request
        self.trouble = ""                    # what went wrong in the last look, or ""
        self.config, self.now, self.post, self.ask = config, now, post, ask
        self.make_pdf, self.toast, self.rules_folder = make_pdf, toast or show_toast, rules_folder
        self.dir = config["data_dir"]
        self.login_trouble = ""              # why the last report needed the API key
        self.bot = None                      # posts the reports if it is set up and connected; see bot.py
        self.store = details.Store(self.dir)
        # Every run, for the weekly digest and /stats: in the database of the settings, or in a file here.
        self.archive = archive or trends.Archive(self.dir, config["database_url"])
        self.history_try, self.history_fails, self.digest_try, self.clean_try = 0, 0, 0, 0
        self.outside, self.stale = config["outside_minutes"] * 60, config["stale_minutes"] * 60
        self.scans = {}
        self.next_look = 0                   # when to look for finished runs again
        self.folder_missing = False
        self.state_file = os.path.join(self.dir, "state.json")
        self.state = self._load_state()
        self._sweep()

    # state: since = everything that ended before this has been handled
    #        reviewed = run id -> boss pulls in it when its review was posted
    #        queue = reports to make. "by": "discord" is for /review: it has an entry of its own next to the one of the app or
    #                the owner, and never uses the Claude Code login. It neither replaces that one nor counts as its review.
    #        last = what happened to the latest report, for the tray menu
    #        digest = the start of the Monday up to which the weekly digest has been dealt with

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

    def _note(self, what, entry):
        self.state["last"] = {"what": what, "name": entry["name"], "at": self.now()}

    def _sweep(self):
        """Work folders that could not be deleted earlier, because a program still had a file in them open."""
        folder, keep = os.path.join(self.dir, "work"), {work_name(q) for q in self.state["queue"]}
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
            if run.world_boss:
                log.info("skipped a world boss")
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

    def enqueue(self, run, by_hand=False, by="app"):
        entry = next((q for q in self.state["queue"] if q["id"] == run.id and from_discord(q) == (by == "discord")), None)
        if entry and entry["encounters"] >= run.encounters and not entry.get("posted"):
            if by_hand:
                entry["next_try"] = 0
            return
        if entry:
            self.state["queue"].remove(entry)
        entry = {"id": run.id, "name": run.name, "encounters": run.encounters, "visits": run.to_dict(), "tries": 0, "next_try": 0,
                 "told": False, "posted": False, "by": by}
        shutil.rmtree(self._work(entry), ignore_errors=True)
        self.state["queue"].append(entry)
        self._note("queued", entry)
        log.info("queued run %s (%s)%s", run.id, run.name, ", asked for in Discord" if by == "discord" else "")

    def _latest(self): return next((r for r in reversed(self.runs(everything=True)) if not r.world_boss), None)

    def request_latest(self):
        """The button. Returns False if there is nothing to review."""
        run = self._latest()
        if not run:
            log.info("run-now: no run found")
            self.toast("No dungeon or raid runs found in your combat logs.")
            return False
        self.enqueue(run, by_hand=True)
        self.save()
        if is_paused(self.dir):
            self.toast("Reviews are paused. This run is saved and will be reviewed when you resume.")
        return True

    def request_from_discord(self):
        """/review. Tells the bot what came of it."""
        run = self._latest()
        if not run:
            return self._tell_bot("none")
        if any(q["id"] == run.id and not from_discord(q) and q["encounters"] >= run.encounters for q in self.state["queue"]):
            return self._tell_bot("waiting", run.name)    # its review is coming anyway
        self.enqueue(run, by="discord")
        self.save()
        self._tell_bot("queued", run.name)

    def _tell_bot(self, what, name=""):
        if self.bot:
            self.bot.review_found(what, plain(name) if name else "")

    # making and posting reports

    def _work(self, entry): return os.path.join(self.dir, "work", work_name(entry))

    def work_queue(self):
        while self._work_through():    # a review from Discord made way for a report
            pass

    def _work_through(self):
        """Returns True if it has to start over with what is in the queue now."""
        for entry in sorted(self.state["queue"], key=from_discord):    # those wait for all the others
            if entry not in self.state["queue"]:    # the review of the app made it unnecessary
                continue
            if self.stop_wanted():
                return False
            if entry["next_try"] <= self.now() and not is_paused(self.dir) and self.gate.enter(entry):
                try:
                    self._try(entry)
                except CutShort:    # nothing of this counts as a try, and what was worked out about the run is kept
                    log.info("run %s: the review asked for in Discord waits, a report goes first", entry["id"])
                    return True
                finally:
                    self.gate.leave()
        return False

    def _report_waits(self):
        """Asked all the time while a review from Discord is being written: is there a report to make now?

        Looks for finished runs like the loop does, which stands still meanwhile. A report that failed is only due again after
        a while, so it can't cut the same review short over and over.
        """
        if is_paused(self.dir):
            return False
        try:
            by_hand = clear_request(self.dir, "run-now")
            if by_hand:
                self.request_latest()
            if by_hand or self.now() >= self.next_look:
                self.next_look = self.now() + POLL
                self.check_logs()
        except Exception as e:    # the loop runs into the same and says so
            log.warning("could not look for finished runs: %s", describe(e))
        return any(not from_discord(q) and q["next_try"] <= self.now() for q in self.state["queue"])

    def stop_wanted(self):
        return self.stopping.is_set() or os.path.exists(request_file(self.dir, "stop"))

    def _try(self, entry):
        try:
            self._make(entry)
            self._send(entry)
        except discord.DiscordError as e:
            self._failed(entry, str(e), discord_down=e.unreachable, wait=e.retry_after)
        except writer.WriterError as e:
            self._failed(entry, str(e), kind=e.kind)
        except render.RenderError as e:
            self._failed(entry, str(e))
        except LogGone:
            self._drop(entry)
        except CutShort:
            raise
        except Exception as e:
            log.error("run %s: unexpected error: %s", entry["id"], describe(e))
            self._failed(entry, "something went wrong, see the app's log")

    def _make(self, entry):
        claude = self.ask or writer.Claude("discord" if from_discord(entry) else "app")
        ask = functools.partial(claude, cancelled=self._report_waits) if from_discord(entry) else claude
        try:
            make_report(logs.Run.from_dict(entry["visits"]), self._work(entry), history.path(self.dir, entry["visits"][0]["instance"]),
                        self.config, ask, self.make_pdf, self.rules_folder, self.archive)
        except process.Interrupted:
            if not from_discord(entry) or self.stop_wanted():
                raise
            raise CutShort from None
        finally:
            if not self.ask:
                self._account(entry, claude)

    def _account(self, entry, claude):
        """What it cost goes in the log. If the API key had to help out, the owner hears about it once."""
        if claude.usage.calls:
            log.info("run %s: Claude API: %s", entry["id"], claude.usage)
        if claude.way == "login":
            self.login_trouble = ""
        elif claude.trouble and claude.way:
            log.warning("run %s: used the API key, because %s", entry["id"], claude.trouble)
            if claude.trouble.kind != self.login_trouble:
                self.toast(f"I used your Claude API key for this review because {claude.trouble}. {LOGIN_AGAIN[claude.trouble.kind]}")
            self.login_trouble = claude.trouble.kind

    def _send(self, entry):
        work = self._work(entry)
        if not entry["posted"]:
            with open(os.path.join(work, "facts.json"), encoding="utf-8") as f:
                data = json.load(f)
            entry["message"] = self._post_report(entry, message(data), os.path.join(work, pdf_name(data)))
            entry["posted"] = True
            self._note("posted", entry)
            if not from_discord(entry):
                self.state["reviewed"][entry["id"]] = entry["encounters"]
                self.state["reviewed"] = dict(list(self.state["reviewed"].items())[-20:])
            self.save()    # from here on a restart must not post it again
            log.info("posted the review of run %s", entry["id"])
        self._keep_details(entry)
        with open(os.path.join(work, "record.json"), encoding="utf-8") as f:
            record = json.load(f)
        history.write_json(history.path(self.dir, entry["visits"][0]["instance"]), record)
        self._keep_run(entry, record)
        done = [q for q in self.state["queue"] if q is entry or not from_discord(entry) and from_discord(q)
                and q["id"] == entry["id"] and q["encounters"] <= entry["encounters"]]
        self.state["queue"] = [q for q in self.state["queue"] if q not in done]
        self.save()
        for q in done:
            shutil.rmtree(self._work(q), ignore_errors=True)

    def _post_report(self, entry, text, file):
        """Through the bot if it is connected, or else the webhook. Returns the ids of the message, or None.

        When the answer of Discord to the bot got lost, the review may be there or not. It then stays in the queue like after
        a webhook that could not be reached, but unlike there it is looked up in the channel before it is posted again. If the
        bot can't do that for too long, the webhook posts it anyway: twice is better than never.
        """
        lost = entry.get("bot_post")    # {"at", "nonce"} of a post by the bot that was never confirmed, and "looks" for it that failed
        ready = self.bot and self.bot.ready()
        if lost and self.bot:
            from .bot import NotSent, Unsure
            found, trouble = None, ""
            if not ready:
                trouble = "the bot is offline, so I can't tell if the review was already posted"
            else:
                try:
                    found = self.bot.find_report(file, lost["at"])
                except (NotSent, Unsure) as e:
                    trouble = f"the bot couldn't check if the review was already posted ({e})"
            if found:
                log.info("run %s: the review was there already", entry["id"])
                return found
            if trouble:
                lost["looks"] = lost.get("looks", 0) + 1    # saved by _failed()
                if not self.bot.stuck() and (lost["looks"] <= LOOKS or self.now() - lost["at"] < LOOKING):
                    raise discord.DiscordError(trouble, unreachable=True)
                log.warning("run %s: %s; using the webhook, so it may be there twice", entry["id"], trouble)
            else:
                log.info("run %s: the review did not arrive, using the webhook", entry["id"])
        elif ready:
            from .bot import NotSent, Unsure
            nonce = os.urandom(12).hex()
            entry["bot_post"] = {"at": self.now(), "nonce": nonce}
            self.save()    # so a crash right after posting is not forgotten either
            try:
                return self.bot.post_report(text, file, nonce)
            except NotSent as e:
                log.warning("run %s: the bot could not post the review (%s), using the webhook", entry["id"], e)
            except Unsure as e:
                raise discord.DiscordError(str(e), unreachable=True) from None
        if entry.pop("bot_post", None):
            self.save()
        return self.post(self.config["discord_webhook_url"], text, file)

    def _keep_run(self, entry, record):
        """For the digest and /stats. Like the details: the review is out, so nothing here may get in the way."""
        try:
            if not self.archive.add(history.read_json(os.path.join(self._work(entry), "facts.json")), record["fixes"]):
                log.warning("run %s: the database can't be reached; the run is kept here and sent later", entry["id"])
        except Exception as e:
            log.warning("run %s: it could not be added to the history: %s", entry["id"], describe(e))

    def send_waiting(self):
        """Runs that the database did not take when they were reviewed. It can be away for days: they wait in files here."""
        if self.now() < self.history_try:
            return
        try:
            sent = self.archive.send_waiting()
            if sent:
                log.info("history: %d run%s that waited went to the database", sent, "" if sent == 1 else "s")
            self.history_fails = 0
        except Exception as e:
            self.history_try = self.now() + HISTORY_AGAIN[min(self.history_fails, len(HISTORY_AGAIN) - 1)]
            if not self.history_fails:
                log.warning("history: the database still can't be used (%s)", e if isinstance(e, trends.Unreachable) else describe(e))
            self.history_fails += 1

    def clean_logs(self):
        """Deletes combat logs that are done with. Only if delete_logs_after_days is set, which is meant for a server that
        gets copies of the logs: there nobody else would ever remove them."""
        days = self.config["delete_logs_after_days"]
        if not days or self.now() < self.clean_try:
            return
        self.clean_try = self.now() + 3600
        waiting = {os.path.abspath(v["file"]) for q in self.state["queue"] for v in q["visits"]}
        try:
            paths = logs.log_files(self.config["log_dir"])
        except OSError:
            return
        for path in paths[:-1]:    # never the newest: "review latest run" and /review need it
            try:
                changed = os.stat(path).st_mtime
                if changed < min(self.now() - days * DAY, self.state["since"]) and os.path.abspath(path) not in waiting:
                    os.remove(path)
                    self.scans.pop(path, None)
                    log.info("deleted a combat log that was last written %d days ago", (self.now() - changed) // DAY)
            except OSError as e:
                log.warning("a combat log could not be deleted (%s)", type(e).__name__)

    def digest(self):
        """Once a week, on Monday morning or as soon after as the app runs: what last week looked like."""
        if not self.config["weekly_digest"] or is_paused(self.dir) or self.now() < self.digest_try:
            return
        end = trends.week_end(self.now())
        if "digest" not in self.state:    # the first start with this: the week that is going on is the first one
            self.state["digest"] = end
            return self.save()
        if self.state["digest"] >= end:
            return
        try:
            text = trends.digest(self.archive, end, commands=bool(self.bot))
            if text:
                self.post(self.config["discord_webhook_url"], text)
                log.info("posted the weekly digest")
        except Exception as e:
            self.digest_try = self.now() + 3600
            safe = isinstance(e, (discord.DiscordError, trends.Unreachable))
            return log.warning("the weekly digest could not be posted: %s", e if safe else describe(e))
        self.state["digest"] = end
        self.save()

    def _keep_details(self, entry):
        """For questions to the bot. The review is out already, so nothing that goes wrong here may get in the way."""
        work = self._work(entry)
        try:
            if os.path.exists(os.path.join(work, "details.json")):
                done = history.read_json(os.path.join(work, "report.json"))
                self.store.save(details.with_report(history.read_json(os.path.join(work, "details.json")), done["report"],
                                                    done["comparison"]), entry.get("message"))
        except Exception as e:
            log.warning("run %s: its details could not be saved: %s", entry["id"], describe(e))

    def _failed(self, entry, reason, discord_down=False, wait=0, kind=""):
        entry["tries"] += 1
        n = entry["tries"]
        delay = RETRY[n - 1] if n <= len(RETRY) else 900 if discord_down else \
            RETRY_LATER[min(n - len(RETRY) - 1, len(RETRY_LATER) - 1)]
        entry["next_try"] = self.now() + max(delay, wait)
        self._note("failed", entry)
        log.warning("run %s, try %d failed: %s", entry["id"], n, reason)
        if from_discord(entry) and not entry["posted"] and not discord_down and (kind in writer.LASTING or n > len(RETRY)):
            return self._give_up(entry, reason, kind)
        if n > len(RETRY) and not entry["told"]:
            text = f"The review for {plain(entry['name'])} is delayed: {reason}. The run is saved and I'll keep trying."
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

    def _give_up(self, entry, reason, kind):
        """A review someone asked for in Discord. They can ask again, so it doesn't stay in the queue for days."""
        self._remove(entry)
        if self.bot and not self.bot.tell_trouble(kind):    # everyone knows already
            return
        try:
            self.post(self.config["discord_webhook_url"], f"I couldn't review {plain(entry['name'])}: {reason}. "
                      "Once that's fixed, use /review again.")
        except discord.DiscordError as e:
            log.warning("the comment could not be posted: %s", e)

    def _remove(self, entry):
        self.state["queue"].remove(entry)
        self._note("failed", entry)
        self.save()
        shutil.rmtree(self._work(entry), ignore_errors=True)

    def _drop(self, entry):
        log.error("run %s: its combat log is gone; dropped", entry["id"])
        text = f"Can't review {plain(entry['name'])}: the combat log was deleted before the review was finished."
        self._remove(entry)
        try:
            self.post(self.config["discord_webhook_url"], text)
        except discord.DiscordError as e:
            log.warning("the comment could not be posted: %s", e)
            self.toast(text)

    # the loop

    def watch(self, restart=None):
        """Runs until it is told to stop. Returns True if it should go on with new settings.

        A stop also ends a report that is being written. It stays in the queue, and what was done of it is kept.
        """
        clear_request(self.dir, "stop")
        clear_request(self.dir, "reload")
        process.interrupted = self.stop_wanted
        try:
            return self._watch(restart)
        except process.Interrupted:
            log.info("stopped; the report that was being written is made at the next start")
        finally:
            process.interrupted = lambda: False
            clear_request(self.dir, "stop")

    def _watch(self, restart):
        self.next_look = 0
        code = seen = code_stamp()
        log.info("watching for finished runs")
        while True:
            if self.stop_wanted():
                log.info("stopped")
                return False
            if clear_request(self.dir, "reload"):
                log.info("reading the settings again")
                for entry in self.state["queue"]:    # the new settings may be what it needed
                    entry["next_try"] = 0
                self.save()
                return True
            by_hand, from_bot = clear_request(self.dir, "run-now"), clear_request(self.dir, "run-now-discord")
            if by_hand or from_bot or self.now() >= self.next_look:
                try:
                    if by_hand:
                        self.request_latest()
                    self.check_logs()    # first, so a run that is over gets its own review and /review has nothing to add
                    if from_bot:
                        self.request_from_discord()
                    self.work_queue()
                    self.send_waiting()
                    self.clean_logs()
                    self.digest()
                    self.trouble = ""
                except Exception as e:    # a full disk or a locked file must not end the watcher
                    self.trouble = describe(e)
                    log.error("unexpected error: %s", self.trouble)
                self.next_look = self.now() + POLL
                # Seen twice and a minute old, so an update that is still being written is left to finish.
                before, seen = seen, code_stamp()
                if code is None:
                    code = seen
                if restart and seen and seen == before != code and self.now() - seen > 60:
                    log.info("the program was updated; restarting")
                    restart()
                    return False
            self.sleep(1)


def from_discord(entry): return entry.get("by") == "discord"    # an entry from before version 1.1.0 has no "by"


def work_name(entry): return entry["id"] + ("-discord" if from_discord(entry) else "")


def make_report(run, work, previous_file, config, ask, make_pdf=render.pdf, rules_folder=None, archive=None):
    """Fills the work folder. Steps that finished in an earlier try are not repeated.

    archive: all earlier runs, for the table of the last few. The writer never sees it."""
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
        analysis = details.Analysis(run)
        data = facts.compute(run, lambda c, s: rules.for_spec(all_rules, c, s), analysis)
        try:
            history.write_json(file("details.json"), details.compute(run, analysis, data))
        except Exception as e:    # only the bot needs them
            log.warning("run %s: no details for the bot: %s", run.id, describe(e))
        history.write_json(file("facts.json"), data)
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
        history.write_json(file("report.json"), {"report": report, "comparison": comparison, "trend": _trend(archive, data)})
        history.write_json(file("record.json"), history.record(data, report, previous))
    out = file(pdf_name(data))
    if not os.path.exists(out):
        done = read("report.json")
        with open(file("report.html"), "w", encoding="utf-8") as f:
            f.write(render.html(data, done["report"], done["comparison"], done.get("trend")))
        make_pdf(file("report.html"), out + ".tmp.pdf", config["browser_path"])
        os.replace(out + ".tmp.pdf", out)
    return out


def _trend(archive, data):
    try:
        return trends.table(archive, data) if archive else None
    except Exception as e:    # the review does without
        log.warning("run %s: no table of the last runs: %s", data["run_id"], describe(e))


def plain(text):
    """Log text for a Discord message: no Markdown, links or mentions."""
    return "".join(c for c in text if c.isalnum() or c in " '-,.")[:80].strip() or "the dungeon"


def pdf_name(data): return f"{facts.slug(render.title(data)) or 'run-review'}.pdf"


def message(data):
    f = data["facts"]
    return f"{plain(render.title(data))}: {f['run.bosses_killed']['text']} killed, {f['run.wipes']['text']}."


def describe(error):
    """Type and place of an error, without its text, which could hold the webhook address, the bot token or the API key."""
    tb = error.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    where = f" at {os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}" if tb else ""
    return type(error).__name__ + where


def code_stamp():
    """When the source code last changed, or None: for the installed app, and if a file disappears during a git pull."""
    folder = os.path.dirname(os.path.abspath(__file__))
    try:
        return max(os.stat(os.path.join(folder, n)).st_mtime for n in os.listdir(folder) if n.endswith(".py"))
    except (OSError, ValueError):
        return None


# Small request files let another process talk to the watcher.

def request_file(folder, name): return os.path.join(folder, name + ".request")


def make_request(folder, name):
    os.makedirs(folder, exist_ok=True)
    with open(request_file(folder, name), "w"):
        pass


def clear_request(folder, name):
    try:
        os.remove(request_file(folder, name))
        return True
    except OSError:
        return False


# Paused is a file as well, so it lasts over a restart. Finished runs still go in the queue.

def is_paused(folder): return os.path.exists(os.path.join(folder, "paused"))


def set_paused(folder, on):
    file = os.path.join(folder, "paused")
    if on:
        os.makedirs(folder, exist_ok=True)
        with open(file, "w"):
            pass
    elif os.path.exists(file):
        os.remove(file)


def stop_watcher(folder, timeout, sleep=time.sleep):
    """Asks the watcher that uses this data folder to stop, and waits for it.

    Returns its lock, held, so nothing else can start in the meantime, or None if it did not stop in time.
    """
    lock = Lock(folder)
    if lock.take():
        return lock
    for _ in range(int(timeout)):
        try:
            make_request(folder, "stop")    # every time, because a watcher that is just starting clears old requests
        except OSError:    # it is being deleted at this moment
            pass
        sleep(1)
        if lock.take():
            clear_request(folder, "stop")    # it may have ended without looking
            return lock
    clear_request(folder, "stop")
    return None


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
