"""The app on a server: notifications go to Discord, settings can come from the environment, copied logs are cleaned up."""
import os
import threading
import time
import unittest
import unittest.mock

from wow_run_reports import config, discord, server, service
from tests.test_logs import Folder

URL = "https://discord.com/api/webhooks/1/very-secret"
DAY = 86400


class Notifications(unittest.TestCase):
    def setUp(self):
        self.posts, self.clock, self.error = [], 1000.0, None
        self.notify = server.Notifier(self.post, lambda: self.clock, lambda: {"discord_webhook_url": URL})

    def post(self, url, text):
        if self.error:
            raise self.error
        self.posts.append((url, text))

    def test_a_notification_is_posted_once(self):
        self.notify("Something went wrong.")
        self.notify("Something went wrong.")
        self.notify("Something else.")
        self.assertEqual(self.posts, [(URL, "Something went wrong."), (URL, "Something else.")])
        self.clock += server.SAME_AGAIN + 1
        self.notify("Something went wrong.")
        self.assertEqual(len(self.posts), 3)

    def test_one_that_could_not_be_posted_is_tried_the_next_time(self):
        self.error = discord.DiscordError("Discord can't be reached", unreachable=True)
        with self.assertLogs("wrr", "WARNING"):
            self.notify("Something went wrong.")
        self.error = None
        self.notify("Something went wrong.")
        self.assertEqual(len(self.posts), 1)

    def test_broken_settings_do_not_stop_anything(self):
        def load():
            raise config.ConfigError("config.json is not valid JSON")
        with self.assertLogs("wrr", "WARNING"):
            server.Notifier(self.post, lambda: self.clock, load)("Hello.")
        self.assertEqual(self.posts, [])


class Token(Folder):
    def test_the_channel_hears_a_month_before_the_year_is_over(self):
        env, start = {"CLAUDE_CODE_OAUTH_TOKEN": "secret-token-1"}, 1_800_000_000.0
        note = lambda days: server.token_note(self.dir, start + days * DAY, env)
        self.assertEqual(server.token_note(self.dir, start, {}), "")    # no token, nothing to say
        self.assertEqual(note(0), "")
        with open(os.path.join(self.dir, "server.json")) as f:
            self.assertNotIn("secret", f.read())
        self.assertEqual(note(300), "")
        text = note(340)
        self.assertIn("These tokens last a year, so it stops working around", text)
        self.assertIn("claude setup-token", text)
        self.assertNotIn("secret", text)
        self.assertEqual(note(341), "")    # once a week is enough
        self.assertTrue(note(348))
        self.assertIn("was due to stop working", note(370))
        env["CLAUDE_CODE_OAUTH_TOKEN"] = "secret-token-2"    # renewed: the year starts again
        self.assertEqual(note(371), "")
        self.assertEqual(note(700), "")
        self.assertTrue(note(371 + 340))


class Settings(Folder):
    def test_settings_from_the_environment_win(self):
        found = config.from_environment({"WRR_DISCORD_WEBHOOK_URL": URL, "WRR_BOT_QUESTIONS_PER_DAY": "5", "WRR_WEEKLY_DIGEST": "false",
                                         "WRR_OUTSIDE_MINUTES": "7.5", "WRR_UNKNOWN": "x", "OTHER": "y"})
        self.assertEqual(found, {"discord_webhook_url": URL, "bot_questions_per_day": 5, "weekly_digest": False, "outside_minutes": 7.5})
        for bad in ({"WRR_WEEKLY_DIGEST": "maybe"}, {"WRR_STALE_MINUTES": "soon"}):
            with self.assertRaises(config.ConfigError):
                config.from_environment(bad)
        file = os.path.join(self.dir, "config.json")
        with open(file, "w") as f:
            f.write('{"discord_webhook_url": "", "claude_model": "opus"}')
        os.environ["WRR_DISCORD_WEBHOOK_URL"] = URL
        self.addCleanup(os.environ.pop, "WRR_DISCORD_WEBHOOK_URL")
        found = config.load(file)
        self.assertEqual((found["discord_webhook_url"], found["claude_model"]), (URL, "opus"))

    def test_days_to_keep_logs(self):
        for bad in (-1, 1.5, "7", True):
            with self.assertRaises(config.ConfigError):
                config.check({**config.DEFAULTS, "delete_logs_after_days": bad})


class Cleaning(Folder):
    def setUp(self):
        super().setUp()
        self.clock = 2_000_000_000.0
        self.logs = os.path.join(self.dir, "logs")
        os.makedirs(self.logs)

    def log(self, name, days_old):
        path = os.path.join(self.logs, name)
        with open(path, "w") as f:
            f.write("x")
        os.utime(path, (self.clock - days_old * DAY,) * 2)
        return path

    def service(self, days):
        settings = {**config.DEFAULTS, "log_dir": self.logs, "data_dir": os.path.join(self.dir, "data"), "discord_webhook_url": URL,
                    "delete_logs_after_days": days}
        return service.Service(settings, now=lambda: self.clock, post=lambda *a: None, toast=lambda text: None)

    def test_old_copies_are_deleted_and_nothing_else(self):
        old = self.log("WoWCombatLog-010130_200000.txt", 30)
        queued = self.log("WoWCombatLog-010230_200000.txt", 30)
        recent = self.log("WoWCombatLog-010330_200000.txt", 3)
        newest = self.log("WoWCombatLog-010430_200000.txt", 30)    # the latest one stays, however old
        other = self.log("notes.txt", 30)
        watcher = self.service(7)
        watcher.state["queue"].append({"id": "1-1", "visits": [{"file": queued}]})
        with self.assertLogs("wrr", "INFO"):
            watcher.clean_logs()
        self.assertEqual(sorted(os.listdir(self.logs)), sorted(os.path.basename(p) for p in (queued, recent, newest, other)))
        self.assertFalse(os.path.exists(old))

    def test_never_unless_it_is_asked_for(self):
        self.log("WoWCombatLog-010130_200000.txt", 300)
        self.log("WoWCombatLog-010430_200000.txt", 300)
        self.service(0).clean_logs()
        self.assertEqual(len(os.listdir(self.logs)), 2)

    def test_not_before_its_runs_were_looked_at(self):
        self.log("WoWCombatLog-010130_200000.txt", 30)
        self.log("WoWCombatLog-010430_200000.txt", 1)
        watcher = self.service(7)
        watcher.state["since"] = self.clock - 40 * DAY    # the watcher has not got that far yet
        watcher.clean_logs()
        self.assertEqual(len(os.listdir(self.logs)), 2)


class Running(Folder):
    def test_it_runs_until_it_is_told_to_stop(self):
        data = os.path.join(self.dir, "data")
        said, stop = [], threading.Event()
        lock = service.Lock(data)
        self.assertTrue(lock.take())
        self.addCleanup(lock.release)
        settings = {**config.DEFAULTS, "log_dir": self.dir, "data_dir": data, "discord_webhook_url": URL}
        with unittest.mock.patch.object(config, "load", return_value=settings), \
                unittest.mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "secret-token"}):
            done = []
            thread = threading.Thread(target=lambda: done.append(server.run(lock, stop, said.append, signals=False)))
            thread.start()
            end = time.time() + 20
            while time.time() < end and not os.path.exists(os.path.join(data, "server.json")):
                time.sleep(0.05)
            self.assertTrue(os.path.exists(os.path.join(data, "state.json")))    # the watcher is at work
            stop.set()
            thread.join(30)
        self.assertEqual((done, said), ([0], []))


if __name__ == "__main__":
    unittest.main()
