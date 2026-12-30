import email.message
import io
import json
import logging
import os
import unittest
import urllib.error

from wow_run_reports import cli, config, discord, history, render, service, writer
from tests.fixture import EPOCH, Log, dungeon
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
        self.start()

    def start(self):
        """A new process: nothing survives but the files."""
        settings = {**config.DEFAULTS, "log_dir": self.dir, "data_dir": self.data, "discord_webhook_url": URL}
        self.service = service.Service(settings, now=lambda: self.clock, post=self.post, ask=self.ask, make_pdf=self.make_pdf,
                                       toast=self.toasts.append, rules_folder=self.dir)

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

    def test_no_boss_and_raids_are_skipped(self):
        Log().enter(0).leave(100).save(self.dir, "010530_200000")
        Log().enter(2000, zone=5).pull(2010, size=20, zone=5).leave(2100).save(self.dir, "010530_203320")
        self.at(9000)
        self.assertEqual((self.posts, self.service.state["queue"]), ([], []))

    def test_failure_is_told_once_and_the_run_is_kept(self):
        dungeon().save(self.dir)
        self.claude_error = writer.WriterError("Claude Code is not signed in, or the sign-in has expired")
        for t in range(2700, 200000, 600):
            self.at(t)
        self.assertEqual(self.posts, [("The run review for Test Cavern is late: Claude Code is not signed in, or the sign-in has "
                                       "expired. It is saved and I will keep trying.", None)])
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
