"""The watcher with a bot next to it: who posts, who asked, and which way the text is written."""
import json
import os
import unittest
from datetime import timedelta
from unittest import mock

from wow_run_reports import api, bot, config, desktop, details, discord, logs, process, service, settings, tray, writer
from tests import fixture, test_service
from tests.fixture import EPOCH, dungeon
from tests.test_app import FakeService, Home, only_own_tests
from tests.test_bot import KEY, TOKEN
from tests.test_report import good
from tests.test_service import URL

FIRST = "Test Cavern run review, Jan 5: 1 boss killed, 2 wipes."


class FakeBot:
    def __init__(self):
        self.up, self.posts, self.fail, self.found, self.looked, self.answers, self.said = True, [], [], None, 0, [], []
        self.broken = False

    def ready(self): return self.up
    def stuck(self): return self.broken

    def post_report(self, text, file, nonce):
        self.posts.append((text, os.path.basename(file), nonce))
        if self.fail:
            raise self.fail.pop(0)
        return {"id": 5000 + len(self.posts), "channel": 100}

    def find_report(self, file, since):
        self.looked += 1
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def review_found(self, what, name): self.answers.append((what, name))

    def tell_trouble(self, kind):
        self.said.append(kind)
        return self.said.count(kind) == 1 or not kind


@only_own_tests
class Posting(test_service.Watcher):
    def setUp(self):
        super().setUp()
        dungeon().save(self.dir)

    def start(self):
        super().start()
        self.bot = self.service.bot = getattr(self, "bot", None) or FakeBot()

    def runs(self): return details.Store(self.data).runs()

    def test_the_bot_posts(self):
        self.at(2700)
        self.assertEqual((self.posts, [p[:2] for p in self.bot.posts]), ([], [(FIRST, "test-cavern-run-review-jan-5.pdf")]))
        self.assertEqual(list(self.runs().values()), [([5001], [])])
        self.start()
        self.at(2800)
        self.assertEqual(len(self.bot.posts), 1)

    def test_the_webhook_when_the_bot_is_away(self):
        self.bot.up = False
        self.at(2700)
        self.assertEqual((len(self.posts), self.bot.posts), (1, []))
        self.assertEqual(list(self.runs().values()), [([], [])])    # a stand-in for the webhook that gives no id

    def test_the_webhook_when_discord_refused_it(self):
        self.bot.fail = [bot.NotSent("no")]
        self.at(2700)
        self.assertEqual((len(self.posts), len(self.bot.posts), self.service.state["queue"]), (1, 1, []))

    def unsure(self):
        self.bot.fail = [bot.Unsure("the connection was lost")]
        self.at(2700)
        self.assertEqual((self.posts, len(self.service.state["queue"])), ([], 1))

    def test_a_post_that_did_arrive(self):
        self.unsure()
        self.start()    # not even a restart makes it post twice
        self.bot.up = False
        self.at(2800)
        self.assertEqual((self.posts, self.bot.looked), ([], 0))    # nobody can look
        self.bot.up, self.bot.found = True, {"id": 5555, "channel": 100}
        self.at(4000)
        self.assertEqual((self.posts, len(self.bot.posts), self.bot.looked, self.service.state["queue"]), ([], 1, 1, []))
        self.assertEqual(list(self.runs().values()), [([5555], [])])

    def test_a_post_that_did_not_arrive(self):
        self.unsure()
        self.at(2800)
        self.assertEqual((len(self.posts), len(self.bot.posts), self.bot.looked), (1, 1, 1))

    def later(self, seconds):
        """The watcher at work for so long. Returns when it posted something, or None."""
        start = int(self.clock - EPOCH)
        for t in range(start, start + seconds, 15):
            self.at(t)
            if self.posts:
                return t - start

    def test_the_bot_never_comes_back(self):
        """Then the webhook posts it in the end. It may be there twice, which is better than not at all."""
        self.unsure()
        self.start()
        self.bot.up = False
        with self.assertLogs("wrr", "WARNING") as log:
            waited = self.later(3 * 3600)
        self.assertTrue(30 * 60 <= waited <= 65 * 60, waited)
        self.assertIn("may be there twice", str(log.output))
        self.assertIn("I can't tell if the review was already posted", self.toasts[0])
        self.assertEqual((self.later(86400), len(self.posts), self.service.state["queue"]), (0, 1, []))

    def test_the_bot_can_not_look(self):
        self.unsure()
        self.bot.found = bot.NotSent("Discord refused it (error 403)")
        self.assertTrue(30 * 60 <= self.later(3 * 3600) <= 65 * 60)
        self.assertEqual((len(self.posts), len(self.bot.posts), self.service.state["queue"]), (1, 1, []))

    def test_the_computer_was_off_after_an_unsure_post(self):
        """The bot gets time to connect, however long ago it was."""
        self.unsure()
        self.start()
        self.bot.up = False
        self.at(90000)
        self.assertEqual(self.posts, [])
        self.bot.up, self.bot.found = True, {"id": 5001, "channel": 100}
        self.at(91000)
        self.assertEqual((self.posts, self.service.state["queue"]), ([], []))

    def test_the_bot_needs_someone_to_fix_it(self):
        self.unsure()
        self.bot.up, self.bot.broken = False, True    # say its token was reset
        self.at(2800)
        self.assertEqual((len(self.posts), len(self.bot.posts), self.service.state["queue"]), (1, 1, []))

    def test_a_crash_right_after_posting(self):
        self.bot.fail = [KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.at(2700)
        self.start()
        self.bot.found = {"id": 5001, "channel": 100}
        self.at(2800)
        self.assertEqual((self.posts, len(self.bot.posts)), ([], 1))

    def test_the_bot_was_removed_after_an_unsure_post(self):
        self.unsure()
        self.start()
        self.service.bot = None
        self.at(4000)
        self.assertEqual(len(self.posts), 1)

    def test_failure_comments_keep_using_the_webhook(self):
        self.claude_error = writer.WriterError("Claude's usage limit has been reached")
        for t in (2700, 2800, 3200, 4200):
            self.at(t)
        self.assertEqual(len(self.posts), 1)
        self.assertIn("is delayed", self.posts[0][0])

    def test_details_that_cannot_be_made_or_saved(self):
        with mock.patch.object(details, "compute", side_effect=ZeroDivisionError):
            self.at(2700)
        self.assertEqual((len(self.bot.posts), self.runs()), (1, {}))
        self.service.request_latest()
        with mock.patch.object(details.Store, "save", side_effect=OSError):
            self.at(2800)
        self.assertEqual((len(self.bot.posts), self.service.state["queue"]), (2, []))


@only_own_tests
class AskedInDiscord(Posting):
    """/review. The real writer.Claude decides; the API and Claude Code are stand-ins."""

    def setUp(self):
        self.key, self.api, self.code = KEY, [], []
        self.trouble = self.login = None    # what is wrong with the API and with the login

        def ask(parts, key, name, schema, system, seconds, usage, cancelled=None):
            self.api.append(key)
            if self.trouble:
                raise api.Trouble(self.trouble, api.SAYS[self.trouble])
            return self.report("".join(parts))

        def code(prompt, *more):
            self.code.append(prompt)
            if self.login:
                raise writer.WriterError("Claude's usage limit has been reached", self.login)
            return self.report(prompt)
        for target, name, value in ((writer.api, "ask", ask), (writer, "ask_claude", code), (writer, "find_claude", lambda c="": "/x/claude")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        super().setUp()

    def report(self, prompt):
        r = good()
        if "There is no previous run." not in prompt:
            r["since_last_time"] = "Much the same as on {{prev.date}}."
        return r

    def start(self):
        super().start()
        self.service.ask = None    # the real one
        self.service.config["claude_api_key"] = self.key

    def review(self, at):
        self.clock = EPOCH + at
        self.service.check_logs()
        self.service.request_from_discord()
        self.service.work_queue()

    def test_the_run_is_reviewed_again(self):
        self.at(2700)
        self.review(2800)
        self.assertEqual((len(self.bot.posts), len(self.api), len(self.code)), (2, 1, 1))    # the first is the app's own
        self.assertEqual(self.bot.answers, [("queued", "Test Cavern")])

    def test_never_with_the_login(self):
        self.at(2700)
        self.code.clear()
        for i, kind in enumerate(api.SAYS):
            self.trouble = kind
            for t in range(4):
                self.review(100000 * (i + 1) + 20000 * t)
        self.trouble, self.service.config["claude_api_key"] = None, ""
        self.review(9900000)
        self.assertEqual((self.code, len(self.bot.posts), self.service.state["queue"]), ([], 1, []))

    def test_the_apps_own_report_uses_the_login(self):
        self.at(2700)
        self.service.request_latest()    # and so does one the owner asks for
        self.at(2800)
        self.assertEqual((len(self.bot.posts), len(self.api), len(self.code), self.toasts), (2, 0, 2, []))

    def test_the_key_helps_out(self):
        self.login = "used"
        with self.assertLogs("wrr", "WARNING") as log:
            self.at(2700)
        self.assertIn("used the API key, because Claude's usage limit has been reached", str(log.output))
        self.assertEqual((len(self.bot.posts), len(self.api), len(self.code)), (1, 1, 1))
        self.assertIn("I used your Claude API key for this review because Claude's usage limit", self.toasts[0])
        self.assertLess(len(self.toasts[0]), 250)
        self.service.request_latest()
        self.at(2800)
        self.assertEqual((len(self.bot.posts), len(self.toasts)), (2, 1))    # one note is enough
        for self.login, t in ((None, 2900), ("used", 3000)):    # until the login has worked again
            self.service.request_latest()
            self.at(t)
        self.assertEqual((len(self.bot.posts), len(self.toasts)), (4, 2))

    def test_without_a_key_it_waits_for_the_login(self):
        self.login, self.service.config["claude_api_key"] = "used", ""
        self.at(2700)
        self.assertEqual((self.bot.posts, self.toasts, self.service.state["queue"][0]["tries"]), ([], [], 1))
        self.login = None
        self.at(2800)
        self.assertEqual((len(self.bot.posts), self.api), (1, []))

    def test_it_does_not_replace_the_apps_own_review(self):
        """Someone uses /review while the group is still inside."""
        self.review(2100)
        self.assertEqual((len(self.bot.posts), self.service.state["reviewed"]), (1, {}))
        self.at(2700)
        self.assertEqual((len(self.bot.posts), len(self.service.state["reviewed"])), (2, 1))

    def test_it_does_not_block_it_either(self):
        self.trouble = "down"
        self.review(2100)    # waits for its next try
        self.assertEqual([q["by"] for q in self.service.state["queue"]], ["discord"])
        self.start()
        self.at(2700)
        self.assertEqual((len(self.bot.posts), len(self.code)), (1, 1))    # written with the login, for the app itself
        self.assertEqual(self.service.state["queue"], [])    # and with that, the other one has no use anymore
        self.assertEqual(os.listdir(os.path.join(self.data, "work")), [])

    def second_run(self):
        """Another run, 10,000 seconds later."""
        with mock.patch.object(fixture, "BASE", fixture.BASE + timedelta(seconds=10000)):
            dungeon().save(self.dir, "010530_224640")

    def writing(self, *happens):
        """What happens while a review from Discord is being written, one for each time. Written means that nothing cut it short."""
        real, happens, self.order = api.ask, list(happens), []

        def ask(parts, key, name, schema, system, seconds, usage, cancelled=lambda: False):
            what = happens.pop(0) if happens else None
            if what:
                what()
            for _ in range(5):
                if process.interrupted() or cancelled():
                    self.order.append("cut")
                    raise process.Interrupted
            self.order.append("discord")
            return real(parts, key, name, schema, system, seconds, usage)
        self.patch_(writer.api, "ask", ask)
        code = writer.ask_claude
        self.patch_(writer, "ask_claude", lambda *a: self.order.append("app") or code(*a))

    def patch_(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def test_a_run_that_ends_while_a_review_is_being_written(self):
        self.at(2700)

        def it_ends():
            self.second_run()
            self.clock = EPOCH + 12700
        self.writing(it_ends)
        self.review(2800)
        self.assertEqual(self.order, ["cut", "app", "discord"])
        self.assertEqual((len(self.bot.posts), self.posts, self.toasts), (3, [], []))    # each of them once
        self.assertEqual((self.service.state["queue"], len(self.service.state["reviewed"])), ([], 2))
        self.assertIsNone(self.service.gate.current)
        self.at(13000)
        self.assertEqual(len(self.bot.posts), 3)

    def test_being_cut_short_is_no_failure(self):
        self.at(2700)
        tries = []

        def it_ends():
            self.second_run()
            self.clock = EPOCH + 12700
        self.writing(it_ends, lambda: tries.append(next((q["tries"], q["told"]) for q in self.service.state["queue"])))
        self.review(2800)
        self.assertEqual(tries, [(0, False)])

    def test_a_report_that_fails_does_not_cut_it_short_forever(self):
        self.at(2700)
        self.login, self.service.config["claude_api_key"] = "signedout", KEY

        def it_ends():
            self.second_run()
            self.clock = EPOCH + 12700
        self.writing(it_ends)
        with mock.patch.object(self.service, "make_pdf", side_effect=self.second_fails):
            self.review(2800)
        self.assertEqual(self.order.count("cut"), 1)
        self.assertEqual([q["by"] for q in self.service.state["queue"]], ["app"])    # waits for its next try
        self.assertEqual(len(self.bot.posts), 2)

    def second_fails(self, html, pdf, browser):
        if "discord" not in pdf:
            raise writer.WriterError("no")
        self.make_pdf(html, pdf, browser)

    def test_the_owner_goes_first_as_well(self):
        self.at(2700)
        self.writing(lambda: service.make_request(self.data, "run-now"))
        self.review(2800)
        self.assertEqual((self.order, len(self.bot.posts)), (["cut", "app"], 2))    # the same run, so once is enough
        self.assertFalse(os.path.exists(service.request_file(self.data, "run-now")))

    def test_a_stop_while_a_review_is_being_written(self):
        self.at(2700)
        service.make_request(self.data, "run-now-discord")
        self.writing(self.service.stopping.set)
        self.service.watch()
        self.assertEqual((self.order, [q["by"] for q in self.service.state["queue"]]), (["cut"], ["discord"]))
        self.start()
        self.at(2900)
        self.assertEqual(len(self.bot.posts), 2)

    def test_a_pause_does_not_cut_it_short(self):
        self.at(2700)

        def it_ends():
            self.second_run()
            self.clock = EPOCH + 12700
            service.set_paused(self.data, True)
        self.writing(it_ends)
        self.review(2800)
        self.assertEqual((self.order, len(self.bot.posts)), (["discord"], 2))

    def test_a_review_that_is_coming_anyway(self):
        self.login = self.trouble = "limit"
        self.at(2700)
        self.review(2701)
        self.assertEqual(self.bot.answers, [("waiting", "Test Cavern")])
        self.assertEqual([q["by"] for q in self.service.state["queue"]], ["app"])
        self.assertEqual((len(self.code), self.api), (1, []))    # and it does not come sooner because of that

    def test_trouble_that_lasts_is_told_once(self):
        self.at(2700)
        self.trouble = "credit"
        for t in (2800, 2900, 3000):
            self.review(t)
        self.assertEqual((len(self.posts), self.service.state["queue"]), (1, []))
        self.assertIn("out of credit", self.posts[0][0])
        self.assertIn("use /review again", self.posts[0][0])

    def test_the_owner_and_discord_ask_for_the_same_run(self):
        self.at(2700)
        self.trouble = "down"
        self.review(2800)
        self.service.request_latest()
        self.assertEqual([q["by"] for q in self.service.state["queue"]], ["discord", "app"])
        self.at(2810)
        self.assertEqual((len(self.bot.posts), len(self.code), self.service.state["queue"]), (2, 2, []))

    def test_nothing_to_review(self):
        for name in os.listdir(self.dir):
            if name.endswith(".txt"):
                os.remove(os.path.join(self.dir, name))
        self.service.request_from_discord()
        self.assertEqual((self.bot.answers, self.toasts), ([("none", "")], []))

    def test_a_queue_from_before(self):
        self.login = "limit"
        self.at(2700)
        for q in self.service.state["queue"]:
            del q["by"]
        self.service.save()
        self.login = None
        self.start()
        self.at(4000)
        self.assertEqual((len(self.bot.posts), self.service.state["queue"]), (1, []))

    def test_the_request_comes_in_its_own_file(self):
        self.at(2700)
        service.make_request(self.data, "run-now-discord")
        self.service.sleep = lambda s: self.service.stopping.set()
        self.service.watch()
        self.assertEqual(self.bot.answers, [("queued", "Test Cavern")])


class NewSettings(Home):
    def save(self, **more):
        os.makedirs(self.home, exist_ok=True)
        return settings.apply(self.dir, more.pop("webhook", ""), more.pop("model", ""), True, **more)

    def test_an_old_config_keeps_everything(self):
        old = {"log_dir": self.dir, "discord_webhook_url": URL, "outside_minutes": 12, "stale_minutes": 31, "claude_path": "C:/x/claude.exe",
               "claude_model": "opus", "browser_path": "", "data_dir": ""}
        self.write(self.config, json.dumps(old))
        found = config.load()
        self.assertEqual({k: found[k] for k in old if k != "data_dir"}, {k: old[k] for k in old if k != "data_dir"})
        self.assertEqual((found["discord_bot_token"], found["claude_api_key"], found["bot_questions_per_day"]), ("", "", 30))
        self.assertEqual(found["claude_api_model"], "claude-opus-5-6")
        self.assertEqual(self.save(token=TOKEN, model="opus"), "")
        found = json.loads(self.read(self.config))
        self.assertEqual({k: found[k] for k in old if k != "log_dir"}, {k: old[k] for k in old if k != "log_dir"})

    def test_the_readme_and_the_example_have_every_setting(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(json.loads(self.read(os.path.join(root, "config.example.json"))), config.DEFAULTS)
        with open(os.path.join(root, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual([k for k in config.DEFAULTS if f"`{k}`" not in text.split("## Settings")[1].split("\n## ")[0]], [])

    def test_secrets(self):
        self.assertEqual(self.save(webhook=URL, token=f" {TOKEN} ", key=KEY, per_day="5"), "")
        self.assertEqual(self.save(), "")    # blank keeps them
        found = config.load()
        self.assertEqual((found["discord_bot_token"], found["claude_api_key"], found["bot_questions_per_day"]), (TOKEN, KEY, 5))
        for more in ({"token": "hello-secret"}, {"key": "sk-ant-oat01-secret-secret-secret-secret"}, {"per_day": "many"}, {"per_day": "1001"},
                     {"per_day": "-1"}):
            wrong = self.save(**more)
            self.assertTrue(wrong, more)
            self.assertNotIn("secret", wrong)
        self.assertEqual(config.load(), found)
        self.assertEqual(self.save(forget={"discord_bot_token", "claude_api_key"}), "")
        found = config.load()
        self.assertEqual((found["discord_bot_token"], found["claude_api_key"], found["discord_webhook_url"]), ("", "", URL))
        self.assertTrue(os.path.exists(service.request_file(self.data, "reload")) or not os.path.isdir(self.data))

    def test_the_external_database(self):
        address = "postgresql://wow:secret-word@db.example/runs?sslmode=require"
        self.assertEqual(self.save(webhook=URL, database=f" {address} "), "")
        self.assertEqual(self.save(), "")    # blank keeps it
        self.assertEqual(config.load()["database_url"], address)
        for wrong in ("db.example", "mysql://wow:secret-word@db.example/runs", "postgresql://wow:secret-word@db.example"):
            said = self.save(database=wrong)
            self.assertIn("The database URL must look like postgresql://user:password@host:5432/database.", said)
            self.assertNotIn("secret", said)
        self.assertEqual(self.save(forget={"database_url"}), "")
        self.assertEqual(config.load()["database_url"], "")

    def test_the_token_of_a_login_is_not_a_key(self):
        self.write(self.config, json.dumps({"claude_api_key": "sk-ant-oat01-secret-secret-secret-secret"}))
        with self.assertRaises(config.ConfigError) as e:
            config.load()
        self.assertNotIn("secret", str(e.exception))

    def test_what_it_says_about_the_bot(self):
        status = lambda state, text="": {"state": state, "text": text, "app": "", "guild": 0}
        self.assertTrue(settings.bot_state("", "", status("connected")).startswith("Off."))
        self.assertEqual(settings.bot_state(TOKEN, KEY, status("connected")), "Connected.")
        self.assertIn("Add a Claude API key", settings.bot_state(TOKEN, "", status("connected")))
        self.assertEqual(settings.bot_state(TOKEN, KEY, status("problem", "Do this.")), "Do this.")
        self.assertIn("Start the app", settings.bot_state(TOKEN, KEY, status("off")))
        self.assertIn("client_id=900000000000000000&", settings.invite_link(TOKEN, status("off")))
        self.assertEqual(settings.invite_link("nonsense", status("off")), "")


@only_own_tests
class TrayAndBot(Home):
    def controller(self, make_bot, **more):
        os.makedirs(self.home, exist_ok=True)
        config.save({**config.DEFAULTS, "log_dir": self.dir, "discord_webhook_url": URL, "discord_bot_token": TOKEN, **more})
        self.patch(bot, STARTING=0)
        lock = service.Lock(self.data)
        self.assertTrue(lock.take())
        self.told, self.services = [], []

        def make_service(*args, **more):
            self.services.append(FakeService(*args, **more))
            return self.services[-1]
        c = tray.Controller(lock, self.told.append, make_service, make_bot=make_bot)
        self.addCleanup(lambda: (c.quit(), c.thread.is_alive() and c.thread.join(10), c.lock.release()))
        return c

    def test_a_bot_that_cannot_start_changes_nothing(self):
        def broken(*a, **k): raise RuntimeError(TOKEN)
        c = self.controller(broken)
        c.thread.start()
        self.until(lambda: self.services and c.bot_problem)
        self.assertEqual((c.view().state, c.view().bot), ("watching", "Discord bot: needs attention"))
        c.say_bot()
        self.assertIn("couldn't start", self.told[-1])

    def test_it_comes_and_goes_with_the_watcher(self):
        made = []

        def make_bot(*args, **more):
            b = mock.Mock(status={"state": "connected", "text": ""}, connected=True, has_key=bool(args[0]["claude_api_key"]))
            made.append(b)
            return b
        c = self.controller(make_bot)
        c.thread.start()
        self.until(lambda: made and self.services and self.services[0].bot)
        self.assertEqual(c.view().bot, "Discord bot: only posting reviews")
        self.assertIn((c.view().bot, c.say_bot), c.menu(c.view()))
        c.review_from_discord()
        self.assertTrue(os.path.exists(service.request_file(self.data, "run-now-discord")))
        c.quit()
        self.until(lambda: not c.thread.is_alive())
        made[0].stop.assert_called_once()

    def test_the_old_bot_is_gone_before_the_new_program_starts(self):
        """Or both of them would answer."""
        order, made = [], mock.Mock(status={"state": "connected", "text": ""}, connected=True)
        made.stop.side_effect = lambda: order.append("bot")
        c = self.controller(lambda *a, **k: made)
        c.launch = lambda *a: order.append(a)
        c.thread.start()
        self.until(lambda: self.services and self.services[0].bot)
        with mock.patch.object(c.lock, "release", lambda: order.append("lock")):
            c._restart()
        self.assertEqual(order, ["bot", "lock", ("tray",)])

    def test_no_token_no_bot(self):
        c = self.controller(lambda *a, **k: self.fail("there is no token"), discord_bot_token="")
        c.thread.start()
        self.until(lambda: self.services)
        self.assertEqual(c.view().bot, "Discord bot: off")


if __name__ == "__main__":
    unittest.main()
