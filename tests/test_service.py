import email.message
import io
import json
import logging
import os
import unittest
import urllib.error
from unittest import mock

from wow_run_reports import cli, config, discord, history, render, service, trends, writer
from tests.fixture import EPOCH, TANK, Log, dungeon, mob, raid, raid_report
from tests.test_logs import Folder
from tests.test_report import good

URL = "https://discord.com/api/webhooks/123/very-secret"


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError(URL, code, "bad " + URL, email.message.Message(), io.BytesIO(body))


class Reply(io.BytesIO):
    pass


class Discord(Folder):
    def send(self, *results, file=None):
        self.requests, self.waits = [], []
        results = list(results)

        def opener(request, timeout):
            self.requests.append(request)
            r = results.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        discord.post(URL, "Hello @everyone", file, opener, self.waits.append)

    def test_file_and_no_mentions(self):
        pdf = os.path.join(self.dir, "a.pdf")
        with open(pdf, "wb") as f:
            f.write(b"%PDF-data")
        self.send(Reply(), file=pdf)
        body = self.requests[0].data
        self.assertIn(b'"allowed_mentions": {"parse": []}', body)
        self.assertIn(b"%PDF-data", body)
        self.assertNotIn("Python-urllib", self.requests[0].get_header("User-agent"))

    def test_rate_limit_waits_as_told(self):
        self.send(http_error(429, b'{"retry_after": 2.5}'), Reply())
        self.assertEqual(self.waits, [3.0])
        with self.assertRaises(discord.DiscordError) as e:
            self.send(http_error(429, b'{"retry_after": 500}'))
        self.assertGreater(e.exception.retry_after, 500)

    def test_errors_never_hold_the_address(self):
        for error in (http_error(500), http_error(404), http_error(400), urllib.error.URLError("no route to " + URL),
                      ValueError("unknown url " + URL), OSError(URL)):
            with self.assertRaises(discord.DiscordError) as e:
                self.send(error)
            self.assertNotIn("secret", str(e.exception) + repr(e.exception))
            self.assertIsNone(e.exception.__context__)

    def test_log_filter(self):
        record = logging.LogRecord("wrr", 20, "", 1, "failed for %s", (URL + "?wait=true",), None)
        cli.Redact().filter(record)
        self.assertNotIn("secret", record.getMessage())


class Watcher(Folder):
    def setUp(self):
        super().setUp()
        logging.getLogger("wrr").addHandler(logging.NullHandler())
        logging.getLogger("wrr").propagate = False
        self.addCleanup(setattr, logging.getLogger("wrr"), "propagate", True)
        self.data = os.path.join(self.dir, "data")
        self.posts, self.toasts, self.asked = [], [], 0
        self.discord_error = self.claude_error = self.pdf_error = None
        self.clock = EPOCH - 100
        self.sleeps = []
        self.start()

    def start(self):
        """A new process: nothing survives but the files."""
        settings = {**config.DEFAULTS, "log_dir": self.dir, "data_dir": self.data, "discord_webhook_url": URL}
        self.service = service.Service(settings, now=lambda: self.clock, post=self.post, ask=self.ask, make_pdf=self.make_pdf,
                                       toast=self.toasts.append, rules_folder=self.dir, sleep=self.sleeps.append,
                                       archive=self.archive() if hasattr(self, "archive") else None)

    def post(self, url, text, file=None):
        if self.discord_error:
            raise self.discord_error
        self.posts.append((text, os.path.basename(file) if file else None))

    def ask(self, prompt, settings):
        self.asked += 1
        if self.claude_error:
            raise self.claude_error
        report = good()
        if "There is no previous run." not in prompt:
            report["since_last_time"] = "Much the same as on {{prev.date}}."
        return report

    def make_pdf(self, html, pdf, browser):
        if self.pdf_error:
            raise self.pdf_error
        with open(pdf, "wb") as f:
            f.write(b"%PDF-")

    def at(self, seconds):
        self.clock = EPOCH + seconds
        self.service.check_logs()
        self.service.work_queue()

    def test_posts_once_after_ten_minutes(self):
        dungeon().save(self.dir)
        self.at(2300)
        self.assertEqual(self.posts, [])
        self.at(2700)
        self.assertEqual(self.posts, [("Test Cavern run review, Jan 5: 1 boss killed, 2 wipes.", "test-cavern-run-review-jan-5.pdf")])
        self.start()
        self.at(2800)
        self.at(90000)
        self.assertEqual(len(self.posts), 1)

    def test_every_run_goes_in_the_history(self):
        dungeon().save(self.dir)
        self.at(2700)
        run, = trends.Archive(self.data).runs()
        self.assertEqual((run["dungeon"], run["facts"]["run.wipes"]["num"], len(run["players"])), ("Test Cavern", 2, 3))
        self.assertEqual({f["player"] for f in run["fixes"]}, {p["key"] for p in run["players"]})
        self.assertTrue(self.service.request_latest())    # the button: the same run again
        self.at(2800)
        self.assertEqual((len(self.posts), len(trends.Archive(self.data).runs())), (2, 1))

    def test_the_third_run_of_a_dungeon_shows_the_last_ones_side_by_side(self):
        seen = []

        def make_pdf(html, pdf, browser):
            with open(html, encoding="utf-8") as f:
                seen.append(f.read())
            self.make_pdf(html, pdf, browser)
        self.service.make_pdf = make_pdf
        dungeon().save(self.dir)
        self.at(2700)
        first, = self.service.archive.runs()
        for days in (-14, -7):    # two earlier weeks
            self.service.archive.add({**first, "run_id": f"901-{days}", "ended": first["ended"] + days * 86400,
                                      "short_date": f"Dec {29 + days // 7 * 7 - 7}"}, [])
        self.assertNotIn("Your last", seen[0])
        self.assertTrue(self.service.request_latest())
        self.at(2800)
        self.assertIn("<h2>Your last 3 runs of this dungeon</h2>", seen[1])
        self.assertIn("<th>Dec 8</th><th>Dec 15</th><th>Jan 5</th>", seen[1])
        self.assertIn("<td>Fenna, share of damage</td><td class=num>68.0%</td><td class=num>68.0%</td><td class=num>68.0%</td>", seen[1])
        self.assertEqual(len(self.service.archive.runs()), 3)

    def test_a_history_that_cannot_be_written_does_not_stop_the_review(self):
        os.makedirs(os.path.join(self.data, "history.db"))    # a folder where the file should be
        dungeon().save(self.dir)
        self.at(2700)
        self.at(2800)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.service.state["queue"], [])

    def test_the_weekly_digest(self):
        dungeon().save(self.dir)
        self.at(2700)
        self.service.digest()    # the first look only notes the week
        monday = trends.week_end(self.clock + 7 * 86400)
        self.clock = monday + 8 * 3600
        self.service.digest()
        self.assertEqual(len(self.posts), 1)
        self.clock = monday + 9 * 3600
        self.discord_error = discord.DiscordError("Discord can't be reached", unreachable=True)
        self.service.digest()
        self.discord_error = None
        self.service.digest()    # not again right away
        self.assertEqual(len(self.posts), 1)
        self.clock += 3601
        self.service.digest()
        self.service.digest()
        self.start()
        self.service.digest()
        self.assertEqual(len(self.posts), 2)
        self.assertIn("**The week in runs, ", self.posts[1][0])
        self.assertIn("1 run and 0.5 hours inside: 1 boss killed, 2 wipes", self.posts[1][0])
        self.assertIsNone(self.posts[1][1])
        self.clock += 7 * 86400    # a week without runs
        self.service.digest()
        self.assertEqual((len(self.posts), self.service.state["digest"]), (2, trends.week_end(self.clock)))

    def test_no_digest_when_it_is_turned_off_or_paused(self):
        dungeon().save(self.dir)
        self.at(2700)
        self.service.digest()
        self.clock = trends.week_end(self.clock + 7 * 86400) + 10 * 3600
        service.set_paused(self.data, True)
        self.service.digest()
        service.set_paused(self.data, False)
        self.service.config["weekly_digest"] = False
        self.service.digest()
        self.assertEqual(len(self.posts), 1)
        self.service.config["weekly_digest"] = True
        self.service.digest()
        self.assertEqual(len(self.posts), 2)

    def test_with_a_database_every_run_gets_there_once_it_can_be_reached(self):
        from tests.test_trends import URL as DATABASE, FakePostgres
        server = FakePostgres()
        server.file, server.down = os.path.join(self.dir, "server.db"), True
        self.archive = lambda: trends.Archive(self.data, DATABASE, server)
        self.start()
        dungeon().save(self.dir)
        with self.assertLogs("wrr", "WARNING") as logged:
            self.at(2700)
            self.service.send_waiting()
            self.service.send_waiting()
        self.assertEqual(len(self.posts), 1)    # the review does not wait for the database
        self.assertEqual(self.service.state["queue"], [])
        self.assertEqual(len(server.asked), 3)    # the table of the last runs, the run itself, and one more try: not at every look
        for line in logged.output:
            self.assertNotIn("secret", line)
            self.assertNotIn("db.example", line)
        self.assertFalse(os.path.exists(os.path.join(self.data, "history.db")))
        server.down = False
        self.start()    # the run that waits survives a restart
        self.service.send_waiting()
        self.assertEqual([r[2] for r in server.rows("wow_runs")], ["Test Cavern"])
        self.service.digest()
        self.clock = trends.week_end(self.clock + 7 * 86400) + 10 * 3600
        self.service.digest()
        self.assertIn("1 run and 0.5 hours inside", self.posts[1][0])

    def test_the_digest_waits_for_the_database(self):
        from tests.test_trends import URL as DATABASE, FakePostgres
        server = FakePostgres()
        server.file = os.path.join(self.dir, "server.db")
        self.archive = lambda: trends.Archive(self.data, DATABASE, server)
        self.start()
        dungeon().save(self.dir)
        self.at(2700)
        self.service.digest()
        self.clock = trends.week_end(self.clock + 7 * 86400) + 10 * 3600
        server.down = True
        with self.assertLogs("wrr", "WARNING") as logged:
            self.service.digest()
        self.assertNotIn("db.example", logged.output[0])
        server.down = False
        self.clock += 3601
        self.service.digest()
        self.assertEqual(len(self.posts), 2)

    def test_old_runs_are_left_alone_on_first_start(self):
        dungeon().save(self.dir)
        os.remove(os.path.join(self.data, "state.json"))
        self.clock = EPOCH + 5000
        self.start()
        self.at(9000)
        self.assertEqual(self.posts, [])

    def test_only_one_facts_file_is_kept(self):
        dungeon().save(self.dir)
        self.at(2700)
        self.assertEqual(os.listdir(os.path.join(self.data, "work")), [])
        self.assertEqual(os.listdir(os.path.join(self.data, "history")), ["901.json"])
        stored = history.load(history.path(self.data, 901))
        self.assertEqual(stored["fixes"][0]["metric"], "brakka.deaths")
        self.assertTrue(os.path.exists(os.path.join(self.dir, "WoWCombatLog-010530_200000.txt")))

        later = dungeon()
        later.lines = [line.replace("01/05/2030", "01/06/2030") for line in later.lines]
        later.save(self.dir, "010630_200000")
        self.at(86400 + 2700)
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(os.listdir(os.path.join(self.data, "history")), ["901.json"])
        stored = history.load(history.path(self.data, 901))
        self.assertEqual((stored["short_date"], stored["prior"]["short_date"]), ("Jan 6", "Jan 5"))
        self.assertNotIn("prior", stored["prior"])

    def test_crash_inside_waits_for_half_an_hour(self):
        Log().enter(0).pull(10).save(self.dir)
        self.at(1700)
        self.assertEqual(self.service.state["queue"], [])
        self.service.work_queue = lambda: None
        self.at(1900)
        self.assertEqual(len(self.service.state["queue"]), 1)

    def silent(self, *more):
        """The game stops logging inside the dungeon, at 1830 seconds. Later lines may follow."""
        log = dungeon()
        log.lines.pop()
        for add in more:
            add(log)
        log.save(self.dir)

    def test_the_way_out_after_a_long_silence_is_not_a_new_run(self):
        self.silent()
        self.at(1830 + 1801)
        self.assertEqual(len(self.posts), 1)
        self.silent(lambda log: log.leave(3930))
        self.at(3930 + 700)
        self.start()
        self.at(90000)
        self.assertEqual(len(self.posts), 1)

    def test_play_after_a_long_silence(self):
        self.silent()
        self.at(1830 + 1801)
        # Only trash after the break: nothing worth a second review.
        trash = lambda log: log.swing(3900, mob(), TANK, 5)
        self.silent(trash)
        self.at(3900 + 1801)
        self.assertEqual(len(self.posts), 1)
        self.silent(trash, lambda log: log.pull(5800).end(5900, True, 100000).leave(6000))
        self.at(6700)
        self.assertEqual(len(self.posts), 2)    # one more boss pull: a new review of the whole run
        self.at(90000)
        self.assertEqual(len(self.posts), 2)

    def test_the_way_out_while_the_review_is_still_waiting(self):
        self.silent()
        self.claude_error = writer.WriterError("Claude's usage limit has been reached")
        self.at(1830 + 1801)
        self.silent(lambda log: log.leave(3930))
        self.at(3930 + 700)
        self.claude_error = None
        self.at(20000)
        self.at(90000)
        self.assertEqual([p[1] is not None for p in self.posts], [True])

    def test_a_later_run_waits_for_an_earlier_one(self):
        first = Log().enter(0).pull(10).save(self.dir, "010530_200000")    # crashed: over after 30 minutes
        os.utime(first, (EPOCH, EPOCH))
        Log().enter(100, zone=5, name="Other").pull(110, zone=5).leave(200).save(self.dir, "010530_200140")
        self.service.work_queue = lambda: None
        self.at(1000)
        self.assertEqual((self.service.state["queue"], len(self.service.runs())), ([], 2))
        self.at(1900)
        self.assertEqual([q["name"] for q in self.service.state["queue"]], ["Test Cavern", "Other"])

    def test_the_combat_log_was_deleted(self):
        path = dungeon().save(self.dir)
        self.claude_error = writer.WriterError("Claude's usage limit has been reached")
        self.clock = EPOCH + 2700
        self.service.check_logs()
        os.remove(path)
        for t in range(2700, 100000, 3600):
            self.at(t)
        self.assertEqual(self.posts, [("Can't review Test Cavern: the combat log was deleted before the review was "
                                       "finished.", None)])
        self.assertEqual(self.service.state["queue"], [])

    def test_a_log_that_is_deleted_later_does_not_matter(self):
        path = dungeon().save(self.dir)
        self.pdf_error = render.RenderError("the browser did not make a PDF")
        self.at(2700)
        os.remove(path)
        self.pdf_error = None
        self.at(2800)
        self.assertEqual([p[1] for p in self.posts], ["test-cavern-run-review-jan-5.pdf"])

    def test_old_work_folders_are_swept(self):
        dungeon().save(self.dir)
        self.pdf_error = render.RenderError("the browser did not make a PDF")
        self.at(2700)
        waiting = self.service.state["queue"][0]["id"]
        os.makedirs(os.path.join(self.data, "work", "901-1", "browser-x"))
        self.start()
        self.assertEqual(os.listdir(os.path.join(self.data, "work")), [waiting])

    def test_no_boss_and_world_bosses_are_skipped(self):
        Log().enter(0).leave(100).save(self.dir, "010530_200000")
        Log().leave(2000).pull(2010, size=40, zone=1).end(2050, True, 40000).leave(2100).save(self.dir, "010530_203320")
        self.at(9000)
        self.assertEqual((self.posts, self.service.state["queue"]), ([], []))

    def test_raids_are_reviewed(self):
        def ask(prompt, settings):
            self.assertIn("This is a raid", prompt)
            work, = os.listdir(os.path.join(self.data, "work"))
            return raid_report(history.read_json(os.path.join(self.data, "work", work, "facts.json")))
        self.service.ask = ask
        raid().save(self.dir)
        self.at(3500)
        self.assertEqual(self.posts, [])
        for t in (3800, 9000):
            self.at(t)
            self.assertEqual(self.posts, [("Test Citadel raid review, Jan 5: 2 bosses killed, 5 wipes.", "test-citadel-raid-review-jan-5.pdf")])
        self.assertTrue(self.service.request_latest())

    def test_failure_is_told_once_and_the_run_is_kept(self):
        dungeon().save(self.dir)
        self.claude_error = writer.WriterError("Claude Code is not signed in, or the sign-in has expired")
        for t in range(2700, 200000, 600):
            self.at(t)
        self.assertEqual(self.posts, [("The review for Test Cavern is delayed: Claude Code is not signed in, or the sign-in has "
                                       "expired. The run is saved and I'll keep trying.", None)])
        self.assertLess(self.asked, 12)
        self.start()    # still there after a restart
        self.claude_error = None
        self.at(400000)
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(self.service.state["queue"], [])

    def test_a_short_problem_is_not_mentioned(self):
        dungeon().save(self.dir)
        self.pdf_error = render.RenderError("the browser did not make a PDF")
        self.at(2700)
        self.pdf_error = None
        self.at(2800)
        self.assertEqual([p[1] for p in self.posts], ["test-cavern-run-review-jan-5.pdf"])
        self.assertEqual(self.asked, 1)    # the text was kept

    def test_discord_down_uses_a_notification(self):
        dungeon().save(self.dir)
        self.discord_error = discord.DiscordError("Discord could not be reached (URLError)", unreachable=True)
        for t in range(2700, 20000, 300):
            self.at(t)
        self.assertEqual((len(self.toasts), self.posts, self.asked), (1, [], 1))
        self.discord_error = None
        self.at(21000)
        self.assertEqual(len(self.posts), 1)

    def test_restart_after_posting_does_not_post_again(self):
        dungeon().save(self.dir)
        write = history.write_json
        self.addCleanup(setattr, history, "write_json", write)

        def full_disk(path, data):
            if "history" in path:
                raise OSError("disk full")
            write(path, data)
        history.write_json = full_disk
        self.at(2700)
        history.write_json = write
        self.start()
        self.at(5000)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.service.state["queue"], [])

    def test_run_now(self):
        self.assertFalse(self.service.request_latest())
        self.assertEqual(len(self.toasts), 1)
        dungeon().save(self.dir)
        self.clock = EPOCH + 2010
        self.assertTrue(self.service.request_latest())
        self.service.work_queue()
        self.assertEqual(len(self.posts), 1)
        self.at(9000)    # the watcher does not post the same run again
        self.assertEqual(len(self.posts), 1)

    def test_run_now_without_a_boss(self):
        Log().enter(0).leave(100).save(self.dir)
        self.assertTrue(self.service.request_latest())

    def test_broken_state_file(self):
        with open(os.path.join(self.data, "state.json"), "w") as f:
            f.write("{oops")
        dungeon().save(self.dir)
        self.clock = EPOCH + 9000
        self.start()
        self.at(9001)
        self.assertEqual(self.posts, [])

    def queue_one(self):
        dungeon().save(self.dir)
        self.clock = EPOCH + 2700
        self.service.check_logs()

    def reading_fails(self, times):
        real, left = open, [times]

        def fake(path, mode="r", *more, **named):
            if str(path).endswith("state.json") and "r" in mode and left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use")
            return real(path, mode, *more, **named)
        return mock.patch("builtins.open", fake)

    def test_state_file_that_is_in_use(self):
        self.queue_one()
        with self.reading_fails(3):
            self.start()
        self.assertEqual((len(self.service.state["queue"]), len(self.sleeps)), (1, 3))
        with self.reading_fails(99), self.assertRaises(OSError):    # the caller tells the user; the queue is left alone
            self.start()
        self.start()
        self.assertEqual(len(self.service.state["queue"]), 1)

    def test_broken_state_file_that_cannot_be_renamed(self):
        file = os.path.join(self.data, "state.json")
        with open(file, "wb") as f:
            f.write(b"\xff\x00")
        real = os.replace

        def replace(a, b):
            if b.endswith(".bad"):
                raise PermissionError(13, "in use")
            real(a, b)
        with mock.patch.object(service.os, "replace", replace):
            self.start()
        self.assertEqual(self.service.state["queue"], [])

    def watch(self, stamps, looks=6):
        """Runs the loop for a number of looks, with these results of code_stamp(). Returns how often it restarted."""
        restarts, stamps = [], list(stamps)

        def sleep(seconds):
            self.clock += service.POLL
            if self.clock > EPOCH + 9000 + looks * service.POLL:
                service.make_request(self.data, "stop")
        self.clock = EPOCH + 9000
        self.service.sleep = sleep
        with mock.patch.object(service, "code_stamp", lambda: stamps.pop(0) if len(stamps) > 1 else stamps[0]):
            self.service.watch(lambda: restarts.append(1))
        return len(restarts)

    def test_restarts_after_an_update(self):
        old, new = EPOCH, EPOCH + 5000
        self.assertEqual(self.watch([old]), 0)
        self.assertEqual(self.watch([old, old, new]), 1)
        self.assertEqual(self.watch([old, None, None, old]), 0)
        self.assertEqual(self.watch([old, old - 50, old]), 0)    # the newest file was missing for a moment
        self.assertEqual(self.watch([old, EPOCH + 9999999]), 0)    # still being written

    def test_code_stamp_while_files_change(self):
        self.assertGreater(service.code_stamp(), 0)
        with mock.patch.object(service.os, "listdir", return_value=["gone.py"]):
            self.assertIsNone(service.code_stamp())

    def test_the_button_cannot_end_the_watcher(self):
        service.make_request(self.data, "run-now")
        self.service.request_latest = mock.Mock(side_effect=OSError("disk full"))
        self.assertEqual(self.watch([EPOCH]), 0)
        self.service.request_latest.assert_called_once()

    def test_unexpected_errors_are_logged_without_their_text(self):
        with self.assertLogs("wrr", "INFO") as seen:
            self.pdf_error = RuntimeError(URL)
            dungeon().save(self.dir)
            self.at(2700)
        self.assertNotIn("secret", str(seen.output))
        self.assertIn("RuntimeError", str(seen.output))

    def test_one_watcher_at_a_time(self):
        a, b = service.Lock(self.data), service.Lock(self.data)
        self.assertTrue(a.take())
        self.assertFalse(b.take())
        a.release()
        self.assertTrue(b.take())
        b.release()

    def test_message_text_is_harmless(self):
        self.assertEqual(service.plain("<@123> **[x](http://y)** `@everyone`"), "123 xhttpy everyone")


class CommandLine(Folder):
    def test_trying_things_out_leaves_no_trace(self):
        log = logging.getLogger("wrr")
        self.addCleanup(setattr, log, "handlers", list(log.handlers))
        data, out = os.path.join(self.dir, "data"), os.path.join(self.dir, "out")
        path = dungeon().save(self.dir)
        with mock.patch.object(config, "load", return_value={**config.DEFAULTS, "log_dir": self.dir, "data_dir": data}), \
                mock.patch.object(service, "make_report", return_value="x.pdf") as make, mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["run-now", "--no-post", "--log", path, "--out", out]), 0)
        make.assert_called_once()
        self.assertFalse(os.path.exists(data))

    def test_a_watcher_that_cannot_start_says_so(self):
        with mock.patch.object(service, "Service", side_effect=PermissionError(13, "in use")), \
                mock.patch.object(service, "show_toast") as toast, self.assertLogs("wrr", "ERROR"):
            self.assertEqual(cli.watch({**config.DEFAULTS, "data_dir": self.dir}), 1)
        toast.assert_called_once()


class Config(Folder):
    def load(self, text):
        path = os.path.join(self.dir, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return config.load(path)

    def test_loading(self):
        self.assertEqual(self.load("\ufeff" + json.dumps({"discord_webhook_url": URL}))["discord_webhook_url"], URL)
        for bad in ('{"discord_webhook_url": "%s' % URL, '{"log_dir": "D:\\battle.net"}', '{"outside_minutes": 0}', "[]",
                    '{"discord_webhook_url": "http://discord.com/api/webhooks/1/very-secret"}',
                    '{"discord_webhook_url": "https://example.com/webhooks/very-secret"}'):
            with self.assertRaises(config.ConfigError) as e:
                self.load(bad)
            self.assertNotIn("secret", str(e.exception))

    def test_example_matches_the_defaults(self):
        with open(os.path.join(config.ROOT, "config.example.json")) as f:
            self.assertEqual(json.load(f), config.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
