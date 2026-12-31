"""The tray app, its settings, updates and the installer's work, without a screen, Windows or the internet."""
import hashlib
import http.server
import io
import json
import logging
import os
import struct
import sys
import threading
import time
import types
import unittest
import urllib.error
from unittest import mock

from wow_run_reports import __version__, cli, config, desktop, history, install, process, rules, service, settings, tray, update
from tests.fixture import EPOCH, dungeon
from tests import test_service
from tests.test_logs import Folder
from tests.test_rules import GOOD
from tests.test_service import URL

try:
    import PIL
except ImportError:
    PIL = None


def only_own_tests(cls):
    """For a class that builds on another one but should not run its tests again."""
    for name in dir(cls):
        if name.startswith("test") and name not in vars(cls):
            setattr(cls, name, None)
    return cls


class Home(Folder):
    """A user's folder and a program folder, as for the installed app."""

    def setUp(self):
        super().setUp()
        log = logging.getLogger("wrr")
        self.addCleanup(setattr, log, "propagate", True)
        before = list(log.handlers)
        self.addCleanup(lambda: [log.removeHandler(h) or h.close() for h in list(log.handlers) if h not in before])
        log.addHandler(logging.NullHandler())
        log.propagate = False
        self.home, self.shipped = os.path.join(self.dir, "home"), os.path.join(self.dir, "program", "rules")
        self.data, self.config = os.path.join(self.home, "data"), os.path.join(self.home, "config.json")
        self.sign_in = []
        self.patch(config, HOME=self.home, PATH=self.config, FROZEN=True)
        self.patch(rules, FOLDER=self.shipped, OWN=os.path.join(self.home, "rules"))
        self.patch(desktop, start_at_sign_in=self.sign_in.append, starts_at_sign_in=lambda: True)
        self.write(os.path.join(self.shipped, "druid-bear.md"), GOOD)

    def patch(self, target, **values):
        for name, value in values.items():
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def until(self, check, what="it"):
        end = time.time() + 10
        while not check():
            self.assertLess(time.time(), end, f"{what} did not happen")
            time.sleep(0.01)


class OwnRules(Home):
    def own(self, name, text): self.write(os.path.join(rules.OWN, name), text)

    def test_the_users_rule_wins_and_new_ones_are_added(self):
        self.own("druid-bear.md", "## bear-swipe\nstatus: confirmed\nsource: player\nchecked: 2030-02-02\n\nMine.\n\n"
                 "## bear-new\nstatus: confirmed\nsource: player\nchecked: 2030-02-02\n\nNew.\n")
        files, problems = rules.load()
        self.assertEqual(problems, [])
        self.assertEqual({r["id"]: r["text"] for r in files["druid-bear"]},
                         {"bear-swipe": "Mine.", "bear-new": "New.", "bear-roar": "The roars may not stack."})

    def test_a_rule_is_replaced_whatever_the_file_is_called(self):
        for name in ("mine.md", "druid.md", "Hunter.md", "Druid-Bear.MD"):
            self.own(name, GOOD.split("## bear-roar")[0].replace("3 enemies\n\n", "4 enemies\n\n"))
            files, problems = rules.load()
            self.assertEqual((problems, [(r["id"], r["values"]) for r in rules.for_spec(files, "druid", "bear")]),
                             ([], [("bear-swipe", {"targets": "4 enemies"}), ("bear-roar", {})]), name)
            self.assertEqual(rules.for_spec(files, "hunter", ""), [], name)
            os.remove(os.path.join(rules.OWN, name))

    def test_a_new_rule_needs_the_name_of_a_class_or_spec(self):
        new = GOOD.split("## bear-roar")[0].replace("bear-swipe", "new-one")
        for name, cls, spec in (("Hunter.md", "hunter", ""), ("DRUID.md", "druid", "bear"), ("Mage-Fire.md", "mage", "fire")):
            self.own(name, new)
            files, problems = rules.load()
            self.assertEqual((problems, "new-one" in [r["id"] for r in rules.for_spec(files, cls, spec)]), ([], True), name)
            os.remove(os.path.join(rules.OWN, name))
        for name in ("mine.md", "hunter-marksmanship.md"):
            self.own(name, new)
            problems = rules.load()[1]
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith(f"your {name}: new-one: never used"), problems)
            os.remove(os.path.join(rules.OWN, name))

    def test_a_mistake_leaves_the_programs_rule_in_place(self):
        self.own("druid-bear.md", GOOD.replace("status: confirmed", "status: maybe"))
        files, problems = rules.load()
        self.assertEqual(sorted(r["id"] for r in files["druid-bear"]), ["bear-roar", "bear-swipe"])
        self.assertTrue(problems[0].startswith("your druid-bear.md: bear-swipe"))
        with mock.patch.object(cli, "say") as say:
            self.assertEqual(cli.check_rules(), 1)
        self.assertIn("your druid-bear.md", str(say.call_args_list))

    def test_no_own_folder(self):
        self.assertEqual(len(rules.load()[0]["druid-bear"]), 2)

    def test_the_note_in_the_folder_is_not_a_rules_file(self):
        rules.prepare_own()
        self.assertEqual(os.listdir(rules.OWN), ["README.txt"])
        self.assertIn(self.shipped, self.read(os.path.join(rules.OWN, "README.txt")))
        self.assertEqual(rules.load()[1], [])


@only_own_tests
class Pause(test_service.Watcher):
    def test_runs_are_kept_for_later(self):
        service.set_paused(self.data, True)
        dungeon().save(self.dir)
        self.at(2700)
        self.assertEqual((self.posts, len(self.service.state["queue"]), self.asked), ([], 1, 0))
        self.start()    # still paused after a restart
        self.at(90000)
        self.assertEqual((self.posts, self.service.state["last"]["what"]), ([], "queued"))
        service.set_paused(self.data, False)
        self.at(90100)
        self.assertEqual((len(self.posts), self.service.state["last"]["what"]), (1, "posted"))

    def test_the_button_says_that_it_is_paused(self):
        dungeon().save(self.dir)
        service.set_paused(self.data, True)
        self.assertTrue(self.service.request_latest())
        self.service.work_queue()
        self.assertEqual((self.posts, len(self.toasts), len(self.service.state["queue"])), ([], 1, 1))

    def test_resuming_twice_is_fine(self):
        service.set_paused(self.data, False)
        self.assertFalse(service.is_paused(self.data))


@only_own_tests
class Stopping(test_service.Watcher):
    def test_a_report_that_is_cut_short_is_made_later(self):
        dungeon().save(self.dir)
        self.clock = EPOCH + 2700
        normal = self.service.ask

        def ask(prompt, settings):
            service.make_request(self.data, "stop")    # the installer, while Claude is busy
            process.run([sys.executable, "-c", "import time; time.sleep(60)"], 50)
        self.service.ask = ask
        start = time.time()
        self.assertFalse(self.service.watch())
        self.assertLess(time.time() - start, 30)
        self.assertFalse(process.interrupted())
        self.assertFalse(os.path.exists(service.request_file(self.data, "stop")))
        entry = self.service.state["queue"][0]
        self.assertEqual((self.posts, entry["tries"], self.service.gate.current), ([], 0, None))
        self.start()
        self.service.ask = normal
        self.at(2800)
        self.assertEqual(len(self.posts), 1)

    def test_new_settings(self):
        self.service.state["queue"].append({"id": "1-1", "next_try": 9e12})
        self.service.sleep = lambda s: service.make_request(self.data, "reload")
        self.service.work_queue = lambda: None
        self.assertTrue(self.service.watch())
        self.assertEqual(self.service.state["queue"][0]["next_try"], 0)

    def test_an_error_is_shown_until_it_is_over(self):
        shown, broken = [], [True, False]

        def check_logs():
            if broken.pop(0):
                raise OSError(28, "disk full")

        def sleep(seconds):
            shown.append(self.service.trouble)
            self.clock += service.POLL
            if not broken:
                self.service.stopping.set()
        self.service.check_logs, self.service.sleep = check_logs, sleep
        self.assertFalse(self.service.watch())
        self.assertIn("OSError", shown[0])
        self.assertEqual(shown[-1], "")

    def test_the_gate(self):
        dungeon().save(self.dir)
        self.service.gate.hold(True)
        self.at(2700)
        self.assertEqual(self.posts, [])
        self.service.gate.hold(False)
        self.at(2701)
        self.assertEqual(len(self.posts), 1)

    def test_stop_and_wait(self):
        lock = service.stop_watcher(self.data, 5)    # nothing is running
        self.assertTrue(lock)
        self.assertFalse(os.path.exists(service.request_file(self.data, "stop")))
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 3:
                lock.release()
        second = service.stop_watcher(self.data, 5, sleep)
        self.assertEqual((bool(second), len(waits)), (True, 3))
        self.assertIsNone(service.stop_watcher(self.data, 2, waits.append))
        self.assertFalse(os.path.exists(service.request_file(self.data, "stop")))
        second.release()

    def test_a_stop_during_the_start_is_not_lost(self):
        lock = service.Lock(self.data)
        self.assertTrue(lock.take())
        ticks = []

        def sleep(seconds):    # of the one that waits; the other one only gets going after the first request
            self.assertLess(len(ticks), 4)
            ticks.append(1)
            if len(ticks) == 1:
                service.clear_request(self.data, "stop")    # what watch() does first
            elif self.service.stop_wanted():
                lock.release()    # and it ends without clearing the request
        found = service.stop_watcher(self.data, 5, sleep)
        self.assertTrue(found)
        found.release()
        self.assertFalse(self.service.stop_wanted())    # nothing is left that ends the next one

    def test_an_old_stop_request_does_not_end_the_next_start(self):
        service.make_request(self.data, "stop")
        looks = []
        self.service.check_logs = lambda: looks.append(1)
        self.service.sleep = lambda s: self.service.stopping.set()
        self.service.watch()
        self.assertEqual(looks, [1])

    def test_last_report_failed(self):
        dungeon().save(self.dir)
        self.pdf_error = RuntimeError("x")
        self.at(2700)
        self.assertEqual(self.service.state["last"], {"what": "failed", "name": "Test Cavern", "at": self.clock})


class FakeService:
    """Runs until it is told to stop, like the real one."""

    def __init__(self, settings, toast, gate):
        self.settings, self.gate, self.stopping = settings, gate, threading.Event()
        self.folder_missing, self.trouble, self.state = False, "", {"queue": []}
        self.crash, self.go_on, self.last_bit = None, threading.Event(), 0

    def watch(self, restart):
        while not self.stopping.wait(0.01):
            if self.crash:
                raise self.crash
            if self.go_on.is_set():
                return True
        time.sleep(self.last_bit)
        return False


class App(Home):
    def setUp(self):
        super().setUp()
        config.save({**config.DEFAULTS, "log_dir": self.dir, "discord_webhook_url": URL})
        self.said, self.made, self.launched = [], [], []
        lock = service.Lock(self.data)
        self.assertTrue(lock.take())
        self.app = tray.Controller(lock, self.said.append, self.make, launch=self.launch)
        self.addCleanup(lambda: self.app.lock.release())
        self.addCleanup(self.finish)

    def make(self, *args, **more):
        self.made.append(FakeService(*args, **more))
        return self.made[-1]

    def launch(self, *arguments):
        self.launched.append(arguments)
        return mock.Mock(poll=lambda: None)

    def finish(self):
        self.app.quit()
        if self.app.thread.ident:
            self.app.thread.join(10)
            self.assertFalse(self.app.thread.is_alive())

    def run_it(self):
        self.app.thread.start()
        self.until(lambda: self.made, "the start")

    def items(self): return dict(i for i in self.app.menu(self.app.view()) if i)

    def test_states(self):
        self.run_it()
        s = self.made[0]
        self.assertEqual(self.app.view().state, "watching")
        self.assertIn("Last review: none yet", self.items())
        s.state["last"] = {"what": "posted", "name": "Test Cavern", "at": time.mktime((2030, 1, 5, 21, 7, 0, 0, 0, -1))}
        self.assertIn("Last review: posted, Test Cavern, Jan 05 21:07", self.items())
        self.app.toggle_pause()
        self.assertEqual(self.app.view().state, "paused")
        self.assertIn("Resume", self.items())
        self.app.gate.enter({"name": "Test Cavern"})
        self.assertEqual((self.app.view().state, self.app.view().headline), ("writing", "writing the review for Test Cavern"))
        self.app.gate.leave()
        s.state["queue"] = [{"name": "Test Cavern", "told": True}]
        self.assertEqual(self.app.view().state, "problem")
        s.state["queue"] = []
        s.folder_missing = True
        self.assertIn("combat log folder", self.app.view().headline)
        s.folder_missing, s.trouble = False, "OSError at x.py:1"
        self.assertIn("OSError", self.app.view().tooltip)
        s.trouble = ""
        self.app.toggle_pause()
        self.assertEqual(self.app.view().state, "watching")
        self.assertIn("Pause", self.items())

    def test_a_crash_is_shown_and_the_watcher_starts_again(self):
        self.run_it()
        self.made[0].crash = RuntimeError(URL)
        self.until(lambda: self.app.crash, "the crash")
        view = self.app.view()
        self.assertEqual(view.state, "problem")
        self.assertIn("RuntimeError", view.headline)
        self.assertNotIn("secret", view.tooltip + str(self.said))
        self.assertEqual(len(self.said), 1)
        self.app.review()    # also ends the wait
        self.until(lambda: len(self.made) == 2, "the restart")
        self.until(lambda: self.app.view().state == "watching", "the good state")

    def test_a_thread_that_is_gone_is_a_problem(self):
        with mock.patch.object(self.app, "_work"):
            self.app.thread = threading.Thread(target=lambda: None)
            self.app.thread.start()
            self.app.thread.join()
        self.assertEqual(self.app.view().state, "problem")

    def test_the_installer_can_stop_it_while_it_waits_after_a_crash(self):
        self.run_it()
        self.made[0].crash = RuntimeError()
        self.until(lambda: self.app.crash, "the crash")
        service.make_request(self.data, "stop")
        self.app.thread.join(10)
        self.assertTrue(self.app.quitting.is_set())

    def test_broken_settings_can_be_fixed(self):
        self.write(self.config, "{oops")
        self.app.thread.start()
        self.until(lambda: self.app.setting_problem, "the problem")
        self.assertEqual((self.app.view().state, self.made), ("problem", []))
        self.assertEqual(settings.apply(self.dir, URL, "", True), "")
        self.until(lambda: self.made, "the start")
        self.assertEqual(self.app.view().state, "watching")

    def test_an_old_stop_request_does_not_hide_broken_settings(self):
        self.write(self.config, "{oops")
        service.make_request(self.data, "stop")
        self.app.thread.start()
        self.until(lambda: self.app.setting_problem, "the problem")
        time.sleep(0.1)
        self.assertEqual((self.app.quitting.is_set(), self.app.view().state), (False, "problem"))
        service.make_request(self.data, "stop")    # a new one does count
        self.app.thread.join(10)
        self.assertTrue(self.app.quitting.is_set())

    def test_settings_with_another_data_folder_can_be_fixed(self):
        elsewhere = os.path.join(self.dir, "elsewhere")
        self.write(self.config, json.dumps({"data_dir": elsewhere, "outside_minutes": 10, "log_dir": 5}))
        self.app.thread.start()    # it waits in the default folder, because the file cannot be used
        self.until(lambda: self.app.setting_problem, "the problem")
        self.assertEqual(settings.apply(self.dir, URL, "", True), "")
        self.until(lambda: self.made, "the start")
        self.assertEqual((self.app.view().state, self.app.dir), ("watching", elsewhere))

    def test_the_window_tells_the_app_that_opened_it(self):
        elsewhere = os.path.join(self.dir, "elsewhere")
        os.makedirs(elsewhere)
        self.write(self.config, "{oops")    # the app has used the other folder since before this mistake
        self.assertEqual(settings.apply(self.dir, URL, "", True, elsewhere), "")
        self.assertTrue(service.clear_request(elsewhere, "reload"))

    def test_no_webhook_is_a_problem(self):
        config.save(config.DEFAULTS)
        self.run_it()
        self.assertIn("webhook", self.app.view().headline)

    def test_new_settings_are_used(self):
        self.run_it()
        first = self.app.lock    # cli.tray() keeps it as well, so it is not freed by going away
        elsewhere = os.path.join(self.dir, "elsewhere")
        config.save({**config.read(), "claude_model": "x", "data_dir": elsewhere})
        self.made[0].go_on.set()
        self.until(lambda: len(self.made) == 2, "the restart")
        self.assertEqual((self.made[1].settings["claude_model"], self.app.dir), ("x", elsewhere))
        old = service.Lock(self.data)
        self.assertTrue(old.take())
        old.release()
        self.assertIsNone(first.handle)
        self.assertFalse(service.Lock(elsewhere).take())

    def test_menu_actions(self):
        with mock.patch.object(desktop, "open_path") as opened:
            self.app.open_rules()
            self.app.open_log()
        self.assertEqual([c.args[0] for c in opened.call_args_list], [rules.OWN, os.path.join(self.data, "wrr.log")])
        self.app.open_settings()
        self.app.open_settings()
        self.assertEqual(self.launched, [("settings", "--tell", self.data)])    # one window at a time
        self.app.review()
        self.assertTrue(service.clear_request(self.data, "run-now"))
        self.app.say_status()
        self.assertEqual(len(self.said), 1)

    def test_quit(self):
        self.run_it()
        self.app.quit()
        self.app.thread.join(10)
        self.assertEqual(self.app.view().headline, "stopping")

    def test_updates(self):
        self.app.now = lambda: 1000000
        self.assertTrue(self.app.update_due())
        with mock.patch.object(update, "newer", return_value=""):
            self.assertTrue(self.app.check_update())
            self.assertEqual(self.said, [])
            self.app.check_update(by_hand=True)
        self.assertIn("up to date", self.said.pop())
        self.assertFalse(self.app.update_due())
        self.app.now = lambda: 1000000 + 86401
        self.assertTrue(self.app.update_due())
        with mock.patch.object(update, "newer", side_effect=update.UpdateError("GitHub asked us to wait")):
            self.assertFalse(self.app.check_update())
            self.assertEqual(self.said, [])
            self.assertFalse(self.app.update_due())
            self.app.check_update(by_hand=True)
        self.assertIn("asked us to wait", self.said.pop())
        with mock.patch.object(update, "newer", return_value="99.0.0"):
            self.app.check_update()
            self.app.check_update()
        self.assertEqual(len(self.said), 1)    # told once
        self.assertIn("Update available: 99.0.0, install now", self.items())
        self.app.gate.enter({"name": "Test Cavern"})
        self.assertIsNone(self.items()["Update available: 99.0.0 (after this review)"])
        self.app.gate.leave()
        again = tray.Controller(self.app.lock, self.said.append)    # known right after a restart
        self.assertEqual(again._available(), "99.0.0")

    def test_damaged_update_file(self):
        self.write(self.app.update_file, '{"checked": 1, "version": "9.9.9", "told": ""}')    # from before "installing"
        self.assertEqual(self.app._read_update_info(), {"checked": 1, "version": "9.9.9", "told": "", "installing": ""})
        for text in ("{", "[]", '{"checked": "x", "version": "9.9.9", "told": ""}', '{"checked": 1, "version": 5, "told": ""}'):
            self.write(self.app.update_file, text)
            self.assertEqual(self.app._read_update_info()["version"], "", text)

    def test_source_code_has_no_updates(self):
        self.patch(config, FROZEN=False)
        self.assertFalse(self.app.update_due())
        self.assertIsNone(self.items()["Updates: run git pull"])

    def install(self, installer, download="setup.exe"):
        self.app.update_info["version"] = "99.0.0"
        with mock.patch.object(update, "download", side_effect=[download]), \
                mock.patch.object(update, "start", side_effect=installer) as start:
            self.app.install_update()
        return start

    def test_an_update_waits_for_the_report(self):
        self.run_it()
        self.app.gate.enter({"name": "Test Cavern"})
        started = []

        def installer(path):
            started.append(self.app.gate.current)
            self.assertFalse(self.app.gate.enter({"name": "Next"}))    # nothing new starts now
            self.app.quit()
            return mock.Mock(poll=lambda: None)
        job = threading.Thread(target=self.install, args=(installer,))
        job.start()
        self.until(lambda: "after this review" in self.app.updating, "the wait")
        time.sleep(0.1)
        self.assertEqual(started, [])
        self.app.gate.leave()
        job.join(10)
        self.assertEqual((started, self.said), ([None], []))

    def test_an_update_that_fails_changes_nothing(self):
        self.patch(tray, INSTALLING=0)
        self.app.quitting = mock.Mock(is_set=lambda: False, wait=lambda s: False, set=self.app.quitting.set)
        for start, download in ((lambda p: mock.Mock(poll=lambda: 5), "x"), (OSError("no"), "x"),
                                (None, update.UpdateError("the installer does not match its SHA-256"))):
            called = self.install(start, download)
            self.assertEqual(called.called, download == "x")
            self.assertIn("update failed", self.said.pop())
            self.assertEqual((self.app.updating, self.app.gate.enter(None)), ("", True))
            self.assertEqual(self.app._read_update_info()["installing"], "")    # already told

    def test_an_update_that_broke_off_is_told_at_the_next_start(self):
        def installer(path):
            self.app.quit()    # stopped by the installer
            return mock.Mock(poll=lambda: None)
        self.install(installer)
        again = tray.Controller(self.app.lock, self.said.append)
        again.tell_failed_update()
        again.tell_failed_update()
        self.assertEqual(len(self.said), 1)
        self.assertIn("The update to 99.0.0 failed", self.said.pop())
        self.install(installer)
        self.patch(tray, __version__="99.0.0")
        tray.Controller(self.app.lock, self.said.append).tell_failed_update()    # this time it worked
        self.assertEqual(self.said, [])


@only_own_tests
class Pystray(App):
    """The thin layer on top, with a stand-in for pystray."""

    def test_run(self):
        shown = []

        class Icon:
            visible = False

            def __init__(self, name, icon, title): self.icon, self.title, self.menu, self.done = icon, title, None, threading.Event()
            def _show(self): pass
            def notify(self, text, title): shown.append(text)
            def stop(self):
                shown.append(("watcher still busy", test.app.thread.is_alive()))
                self.done.set()

            def run(self, setup):
                thread = threading.Thread(target=setup, args=(self,))
                thread.start()
                test.until(lambda: self.visible and self.icon == "watching", "the icon")
                texts = {i.text: i for i in self.menu.items if i != "-"}
                shown.append(texts)
                test.until(lambda: test.made, "the start")
                test.made[0].last_bit = 0.3    # a message is on its way to Discord
                texts["Pause"].action(self, None)
                test.until(lambda: self.icon == "paused", "the pause")
                texts["Rules folder"].action(self, None)    # fails, and says so
                next(i for t, i in texts.items() if t.startswith("Quit")).action(self, None)
                self.done.wait(10)
                thread.join(10)

        class Menu:
            SEPARATOR = "-"

            def __init__(self, *items): self.items = items

        test = self
        item = lambda text, action, enabled, default: types.SimpleNamespace(text=text, action=action, enabled=enabled, default=default)
        fake = types.SimpleNamespace(Icon=Icon, Menu=Menu, MenuItem=item)
        icons = types.SimpleNamespace(draw=lambda state: state)
        self.patch(tray, Controller=lambda lock, notify: self.app)
        self.patch(desktop, open_path=mock.Mock(side_effect=OSError("no")))
        self.app.notify = shown.append
        self.app.update_info["installing"] = "99.0.0"
        with mock.patch.dict(sys.modules, {"pystray": fake, "wow_run_reports.icons": icons}), \
                mock.patch.object(sys.modules["wow_run_reports"], "icons", icons, create=True), \
                mock.patch.object(update, "newer", return_value=""):
            tray.run(self.app.lock)
        self.assertFalse(self.app.thread.is_alive())
        menu = next(s for s in shown if isinstance(s, dict))
        self.assertTrue(menu["Watching for finished runs"].default)
        self.assertIn("That didn't work. Open the log for details.", shown)
        self.assertIn(("watcher still busy", False), shown)
        self.assertTrue([s for s in shown if isinstance(s, str) and "99.0.0 failed" in s])

    @unittest.skipUnless(PIL, "Pillow is not installed")
    def test_icons_differ_by_shape_and_keep_the_mark(self):
        from wow_run_reports import icons
        plain = icons.draw("watching")
        drawn = [icons.draw(s) for s in ("writing", "problem", "paused")]
        grey = {i.convert("L").tobytes() for i in [plain, *drawn]}
        self.assertEqual(len(grey), 4)
        for i in drawn:
            self.assertEqual(i.crop((0, 0, 256, 110)).tobytes(), plain.crop((0, 0, 256, 110)).tobytes())


class SecondStart(Home):
    def test_it_says_so_and_ends(self):
        lock = service.Lock(self.data)
        self.assertTrue(lock.take())
        with mock.patch.object(service, "show_toast") as toast, mock.patch.object(tray, "run") as run, mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["tray"]), 0)
        toast.assert_called_once()
        run.assert_not_called()
        lock.release()

    def test_run_now_starts_the_app(self):
        config.save({**config.DEFAULTS, "discord_webhook_url": URL})
        with mock.patch.object(desktop, "launch") as launch, mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["run-now"]), 0)
        launch.assert_called_once_with("tray")
        self.assertTrue(service.clear_request(self.data, "run-now"))

    def test_stop_works_with_broken_settings(self):
        self.write(self.config, "{oops")
        self.assertEqual(cli.main(["stop", "--wait", "1"]), 0)
        lock = service.Lock(self.data)
        lock.take()
        with mock.patch.object(service.time, "sleep"), mock.patch.object(cli, "say"):
            self.assertEqual(cli.main(["stop", "--wait", "1"]), 3)    # setup.iss looks for this number
        lock.release()


class Settings(Home):
    def test_saving(self):
        config.save({**config.DEFAULTS, "outside_minutes": 7})
        os.makedirs(self.data)
        self.assertIn("That folder doesn't exist", settings.apply("/no/such/folder", URL, "", True))
        self.assertIn("webhook", settings.apply(self.dir, "", "", True))
        wrong = settings.apply(self.dir, "https://example.com/webhooks/very-secret", "", True)
        self.assertIn("look like a Discord webhook", wrong)
        self.assertNotIn("secret", wrong)
        self.assertEqual((self.sign_in, config.read()["log_dir"]), ([], config.DEFAULTS["log_dir"]))
        self.assertEqual(settings.apply(f' "{self.dir}" ', f" {URL} ", " opus ", False), "")
        found = config.load()
        self.assertEqual((found["discord_webhook_url"], found["claude_model"], found["outside_minutes"], self.sign_in),
                         (URL, "opus", 7, [False]))
        self.assertTrue(service.clear_request(self.data, "reload"))
        self.assertEqual(settings.apply(self.dir, "", "", True), "")    # empty keeps the address
        self.assertEqual(config.load()["discord_webhook_url"], URL)

    def window(self):
        """Makes the window with a stand-in for tkinter, because the build server has no screen."""
        kit = mock.MagicMock(TclError=RuntimeError)
        with mock.patch.dict(sys.modules, {"tkinter": kit, "tkinter.ttk": kit.ttk, "tkinter.filedialog": kit.filedialog}):
            settings.window(smoke=True)
        return kit

    def test_the_window_never_shows_the_address(self):
        config.save({**config.DEFAULTS, "discord_webhook_url": URL, "discord_bot_token": "secret" * 4 + ".secret." + "secret" * 5,
                     "claude_api_key": "sk-ant-api03-" + "secret" * 5,
                     "database_url": "postgresql://secret:secret@secret.example/secret"})
        kit = self.window()
        self.assertNotIn("secret", str(kit.mock_calls))
        shows = [c.kwargs.get("show") for c in kit.ttk.Entry.call_args_list]
        # the webhook, the bot token, the API key and the database stay hidden
        self.assertEqual(shows, [None, "\u2022", "\u2022", None, "\u2022", None, None, "\u2022", None])

    def test_a_server_needs_no_webhook(self):
        target = "me@box:/srv/logs"
        self.assertIn("user@server:/folder", settings.apply(self.dir, "", "", False, server="box"))
        self.assertEqual(settings.apply(self.dir, "", "", False, server=target), "")
        self.assertEqual(config.load()["server"], target)
        self.assertEqual(settings.apply(self.dir, "", "", False), "")    # other callers leave it alone
        self.assertEqual(config.load()["server"], target)

    def test_only_the_installed_app_has_the_choice_to_start_at_sign_in(self):
        self.assertEqual(self.window().ttk.Checkbutton.call_count, 1)
        self.patch(config, FROZEN=False)
        self.assertEqual(self.window().ttk.Checkbutton.call_count, 0)

    def test_a_broken_file_is_replaced(self):
        self.write(self.config, '{"discord_webhook_url": "%s' % URL)
        data, problem = settings.current()
        self.assertEqual(data, config.DEFAULTS)
        self.assertNotIn("secret", problem)
        self.assertEqual(settings.apply(self.dir, URL, "", True), "")
        self.assertEqual(config.load()["log_dir"], self.dir.replace("\\", "/"))


class SignIn(unittest.TestCase):
    def test_source_code_leaves_the_installed_app_alone(self):
        registry = mock.MagicMock()
        for frozen in (False, True):
            with mock.patch.dict(sys.modules, {"winreg": registry}), mock.patch.object(desktop, "WINDOWS", True), \
                    mock.patch.object(config, "FROZEN", frozen):
                desktop.start_at_sign_in(True)
                self.assertEqual(desktop.starts_at_sign_in(), frozen)
                desktop.start_at_sign_in(False)
            self.assertEqual((registry.SetValueEx.call_count, registry.DeleteValue.call_count), (int(frozen), int(frozen)))


class Updates(Folder):
    def web(self, pages):
        """pages: address -> bytes or an exception."""
        self.asked = []

        def open_url(url):
            self.asked.append(url)
            page = pages[url]
            if isinstance(page, Exception):
                raise page
            return io.BytesIO(page)
        return open_url

    def release(self, tag, *files):
        return self.web({update.LATEST: json.dumps({"tag_name": tag, "assets": [{"name": f} for f in files]}).encode()})

    def test_newer(self):
        files = ("WoW-run-reports-setup-99.0.0.exe", "WoW-run-reports-setup-99.0.0.exe.sha256")
        self.assertEqual(update.newer(self.release("v99.0.0", *files)), "99.0.0")
        for tag in ("v" + __version__, "v0.9.9", "v99.0.0-rc1", "nightly"):
            self.assertEqual(update.newer(self.release(tag)), "", tag)
        with self.assertRaises(update.UpdateError):
            update.newer(self.release("v99.0.0", files[0]))
        self.assertGreater(update.number("1.10.0"), update.number("1.9.9"))

    def test_no_answer(self):
        error = lambda code: urllib.error.HTTPError(update.LATEST, code, "", {}, io.BytesIO())
        self.assertEqual(update.newer(self.web({update.LATEST: error(404)})), "")
        for page in (error(403), error(429), error(500), urllib.error.URLError("offline"), TimeoutError(), b"<html>", b"[]", b"{}"):
            with self.assertRaises(update.UpdateError):
                update.newer(self.web({update.LATEST: page}))

    def test_download(self):
        folder, base = os.path.join(self.dir, "updates"), update.DOWNLOADS + "v99.0.0/WoW-run-reports-setup-99.0.0.exe"
        good = hashlib.sha256(b"setup").hexdigest().encode() + b"  WoW-run-reports-setup-99.0.0.exe\n"
        path = update.download("99.0.0", folder, self.web({base: b"setup", base + ".sha256": good}))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"setup")
        for pages in ({base: b"other", base + ".sha256": good}, {base: b"setup", base + ".sha256": b"<html>"},
                      {base: OSError(), base + ".sha256": good}):
            with self.assertRaises(update.UpdateError):
                update.download("99.0.0", folder, self.web(pages))
            self.assertFalse(os.path.exists(folder))

    def test_a_download_that_never_ends(self):
        folder, base = os.path.join(self.dir, "updates"), update.DOWNLOADS + "v99.0.0/WoW-run-reports-setup-99.0.0.exe"
        pages = {base: b"setup", base + ".sha256": hashlib.sha256(b"setup").hexdigest().encode()}
        with mock.patch.object(update, "MAX_SIZE", 4), self.assertRaises(update.UpdateError) as e:
            update.download("99.0.0", folder, self.web(pages))
        self.assertIn("larger than expected", str(e.exception))
        self.assertFalse(os.path.exists(folder))

    def test_redirects_stay_on_https(self):
        asked = []

        class Server(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(302 if self.path == "/" else 200)
                self.send_header("Location", "/next")
                self.end_headers()

            def log_message(self, *args): pass
        with http.server.HTTPServer(("127.0.0.1", 0), Server) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with mock.patch.dict(os.environ, {"no_proxy": "*"}), self.assertRaises(urllib.error.URLError) as e:
                update._open(f"http://127.0.0.1:{server.server_port}/")
            server.shutdown()
        self.assertIn("https", str(e.exception))
        self.assertEqual(asked, ["/"])

    def test_addresses(self):
        self.assertTrue(update.LATEST.startswith("https://api.github.com/repos/"))
        self.assertTrue(update.DOWNLOADS.startswith("https://github.com/"))

    def test_the_installer_is_started_without_questions(self):
        path = os.path.join(self.dir, "setup.exe")
        with mock.patch.object(update.subprocess, "Popen") as started:
            self.assertIs(update.start(path), started.return_value)
        self.assertEqual(started.call_args.args[0], [path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"])
        self.assertEqual(started.call_args.kwargs["cwd"], self.dir)
        with mock.patch.object(update.subprocess, "Popen", side_effect=OSError("no")), self.assertRaises(update.UpdateError):
            update.start(path)

    def test_nothing_but_a_plain_agent_is_sent(self):
        with mock.patch("urllib.request.OpenerDirector.open") as opened:
            update._open(update.LATEST)
        self.assertEqual(opened.call_args.args[0].header_items(), [("User-agent", "wow-run-reports")])


class Installing(Home):
    def setUp(self):
        super().setUp()
        self.answers, self.result = os.path.join(self.dir, "answers.txt"), os.path.join(self.dir, "result.txt")

    def set_up(self, checks=lambda: ["ok      fine"], sleep=None, **answers):
        self.write(self.answers, "\ufeff" + "".join(f"{k}={v}\r\n" for k, v in answers.items()))
        real = install.set_up

        def set_up(*args, **more):
            self.assertEqual(self.read(self.answers), "")    # emptied before anything else, whatever happens after
            return real(*args, **more)
        with mock.patch.object(install, "set_up", set_up):
            code = install.run(self.answers, self.result, checks, sleep)
        self.assertEqual(self.read(self.answers), "")
        with open(self.result, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("\ufeff"))    # Inno Setup needs it to read the file as UTF-8
        return code, text[1:]

    def test_first_time(self):
        code, text = self.set_up(old_shortcut="", config_file="", log_dir=r"D:\Games\Logs", webhook=URL, sign_in="1",
                                 first="1")
        self.assertEqual((code, text, self.sign_in), (0, "ok      fine", [True]))
        found = config.load()
        self.assertEqual((found["log_dir"], found["discord_webhook_url"], found["data_dir"]), ("D:/Games/Logs", URL, self.data))
        self.assertTrue(os.path.exists(os.path.join(rules.OWN, "README.txt")))

    def test_a_bad_answer_is_told_without_the_address(self):
        code, text = self.set_up(log_dir="D:/x", webhook="https://example.com/very-secret")
        self.assertEqual(code, 1)
        self.assertNotIn("secret", text)
        self.assertFalse(os.path.exists(self.config))
        with mock.patch.object(config, "save", side_effect=RuntimeError(URL)):
            code, text = self.set_up(webhook=URL)
        self.assertEqual((code, "secret" in text), (1, False))

    def test_again_keeps_everything(self):
        before = self.write(self.config, json.dumps({"outside_minutes": 11, "discord_webhook_url": URL}))
        before = self.read(before)
        self.assertEqual(self.set_up(log_dir="D:/other", webhook="")[0], 0)
        self.assertEqual((self.read(self.config), self.sign_in), (before, []))

    def test_config_file(self):
        given = self.write(os.path.join(self.dir, "given.json"), json.dumps({"outside_minutes": 12}))
        self.assertEqual(self.set_up(config_file=given, log_dir="D:/other", webhook="")[0], 0)
        self.assertEqual(config.load()["outside_minutes"], 12)

    def test_a_config_file_that_is_not_there(self):
        gone = os.path.join(self.dir, "gone.json")
        code, text = self.set_up(config_file=gone, log_dir="D:/other", webhook="", sign_in="1")
        self.assertEqual((code, os.path.exists(self.config), self.sign_in), (1, False, []))
        self.assertIn("not found: " + gone, text)

    def old_setup(self, **more):
        self.old = os.path.join(self.dir, "clone")
        self.old_data = os.path.join(self.old, "data")
        self.write(os.path.join(self.old, "config.json"),
                   json.dumps({"log_dir": self.dir, "discord_webhook_url": URL, "outside_minutes": 9, **more}))
        self.state = {"since": 5.0, "queue": [{"id": "901-1", "visits": []}], "reviewed": {"901-0": 2}}
        self.write(os.path.join(self.old_data, "state.json"), json.dumps(self.state))
        self.write(os.path.join(self.old_data, "history", "901.json"), "{}")
        self.write(os.path.join(self.old_data, "work", "901-1", "facts.json"), "{}")
        self.write(os.path.join(self.old_data, "watcher.lock"), "")
        self.write(os.path.join(self.old, "rules", "druid-bear.md"), GOOD)
        self.shortcut = self.write(os.path.join(self.dir, "Startup", "WoW run reports.lnk"), "")
        self.write(os.path.join(self.old, "wrr.py"), "")
        self.link(self.old)

    def link(self, folder):
        text = lambda t: struct.pack("<H", len(t)) + t.encode("utf-16-le")
        with open(self.shortcut, "wb") as f:
            f.write(struct.pack("<I16xI52x", 76, 1 | 2 | 4 | 16 | 32 | 0x80) + struct.pack("<H6x", 6) + struct.pack("<I8x", 12) +
                    text("Posts a review") + text(folder) + text("wrr.py watch"))

    def tree(self, folder):
        return {os.path.relpath(os.path.join(d, f), folder): self.read(os.path.join(d, f)) for d, _, fs in os.walk(folder) for f in fs}

    def move(self, **more): return self.set_up(old_shortcut=self.shortcut, sign_in="1", **more)

    def test_taking_over(self):
        self.old_setup()
        self.write(os.path.join(self.old, "rules", "druid-bear.md"),
                   GOOD.replace("3 enemies\n\n", "4 enemies\n\n").replace("\n", "\r\n") +
                   "\n## bear-mine\nstatus: nonsense\nsource: player\nchecked: 2030-01-01\n\nMine.\n")
        before = self.tree(self.old)
        code, text = self.move()
        self.assertEqual(code, 0, text)
        self.assertNotIn("secret", text)
        self.assertIn("bear-swipe, bear-mine", text)
        self.assertEqual(self.tree(self.old), before)    # the clone is as it was
        self.assertFalse(os.path.exists(self.shortcut))
        found = config.load()
        self.assertEqual((found["discord_webhook_url"], found["outside_minutes"], found["data_dir"]), (URL, 9, self.data))
        self.assertEqual(history.read_json(os.path.join(self.data, "state.json")), self.state)
        self.assertTrue(os.path.exists(os.path.join(self.data, "work", "901-1", "facts.json")))
        self.assertTrue(os.path.exists(os.path.join(self.data, "history", "901.json")))
        files, problems = rules.load()
        self.assertEqual({r["id"]: r["values"] for r in files["druid-bear"]}, {"bear-swipe": {"targets": "4 enemies"}, "bear-roar": {}})
        self.assertEqual(len(problems), 1)    # bear-mine

    def test_the_old_button_opens_the_new_program(self):
        for kept in (False, True):    # also if there are settings already
            self.old_setup()
            old = self.write(os.path.join(self.old, "Review latest run.lnk"), "starts the clone")
            new = self.write(os.path.join(self.dir, "Start menu.lnk"), "starts the app")
            code, text = self.move(button=new)
            self.assertEqual((code, self.read(old), os.path.exists(self.config)), (0, "starts the app", True))
            self.assertIn("will keep working", text)
            self.assertNotIn("PROBLEM", text)
        self.assertEqual([f for f in os.listdir(self.old) if "lnk" in f], ["Review latest run.lnk"])

    def test_an_old_button_that_cannot_be_changed(self):
        self.old_setup()
        old = self.write(os.path.join(self.old, "Review latest run.lnk"), "starts the clone")
        code, text = self.move(button=os.path.join(self.dir, "gone.lnk"))
        self.assertEqual((code, self.read(old), os.path.exists(self.config)), (0, "starts the clone", True))
        self.assertIn("PROBLEM The shortcut " + old, text)
        self.assertIn("twice", text)

    def test_rules_that_are_the_same_are_not_copied(self):
        self.old_setup()
        self.write(os.path.join(self.old, "rules", "druid-bear.md"), "Another note.\r\n\r\n" + GOOD.split("\n\n", 1)[1]
                   .replace("Swipe, Maul", "Swipe,Maul").replace("\n", "\r\n"))
        published = GOOD.replace("The roars", "Roars")
        self.patch(install, PUBLISHED={install.fingerprint(r) for r in rules.parse(published)[0]})
        self.write(os.path.join(self.old, "rules", "older.md"), published)
        self.assertEqual(self.move()[0], 0)
        self.assertEqual(os.listdir(rules.OWN), ["README.txt"])

    def test_the_old_data_folder_can_be_elsewhere(self):
        self.old_setup(data_dir=os.path.join(self.dir, "far"))
        os.rename(self.old_data, os.path.join(self.dir, "far"))
        self.assertEqual(self.move()[0], 0)
        self.assertEqual(history.read_json(os.path.join(self.data, "state.json")), self.state)

    def test_the_old_watcher_is_stopped_first(self):
        self.old_setup()
        lock = service.Lock(self.old_data)
        lock.take()
        asked = []

        def sleep(seconds):
            asked.append(os.path.exists(service.request_file(self.old_data, "stop")))
            self.assertFalse(os.path.exists(self.data))
            if len(asked) == 2:
                self.state["reviewed"]["901-1"] = 3    # it finished what it was doing
                self.write(os.path.join(self.old_data, "state.json"), json.dumps(self.state))
                lock.release()
        self.assertEqual(self.move(sleep=sleep)[0], 0)
        self.assertEqual((asked, history.read_json(os.path.join(self.data, "state.json"))), ([True, True], self.state))

    def test_an_old_watcher_that_does_not_stop(self):
        self.old_setup()
        lock = service.Lock(self.old_data)
        lock.take()
        code, text = self.move(sleep=lambda s: None)
        lock.release()
        self.assertEqual(code, 1)
        self.assertIn("still running", text)
        self.assertTrue(os.path.exists(self.shortcut))    # so it can be tried again
        self.assertFalse(os.path.exists(self.config))
        self.assertEqual(self.move()[0], 0)

    def test_an_old_setup_next_to_a_new_one_is_only_stopped(self):
        self.old_setup()
        config.save({**config.DEFAULTS, "outside_minutes": 33})
        self.assertEqual(self.move()[0], 0)
        self.assertEqual((config.load()["outside_minutes"], os.path.exists(self.data), os.path.exists(self.shortcut)), (33, False, False))

    def test_a_shortcut_to_a_folder_that_is_gone(self):
        self.old_setup()
        self.link(os.path.join(self.dir, "gone"))
        self.assertEqual(self.move(log_dir="D:/x", webhook=URL)[0], 0)
        self.assertEqual((config.load()["log_dir"], os.path.exists(self.shortcut)), ("D:/x", False))

    def test_a_shortcut_that_cannot_be_read(self):
        self.old_setup()
        for data in (b"", b"x" * 100, b"\x4c\0\0\0" + b"\xff" * 90):
            with open(self.shortcut, "wb") as f:
                f.write(data)
            code, text = self.move()
            self.assertEqual((code, os.path.exists(self.shortcut), os.path.exists(self.config)), (1, True, False))
            self.assertIn("sign out", text)

    def test_an_old_config_with_a_mistake(self):
        self.old_setup()
        self.write(os.path.join(self.old, "config.json"), '{"log_dir": "D:\\games"')
        code, text = self.move()
        self.assertEqual((code, config.load()["discord_webhook_url"]), (0, ""))
        self.assertIn("could not be read", text)
        self.assertEqual(history.read_json(os.path.join(self.data, "state.json")), self.state)


class Release(unittest.TestCase):
    def test_file_names_match_what_the_updates_look_for(self):
        with open(os.path.join(config.ROOT, "installer", "setup.iss"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("OutputBaseFilename=" + update.installer_name("{#AppVersion}").removesuffix(".exe"), script)
        self.assertIn(f"RunName = '{desktop.RUN_NAME}'", script)
        self.assertIn(f'#define AppName "{config.NAME}"', script)
        self.assertTrue(update.number(__version__))
        self.assertNotIn("LoadStringsFromFile(AnswersFile", script)    # it holds the webhook address

    def test_the_rules_published_before_are_not_the_current_ones(self):
        self.assertFalse({install.fingerprint(r) for f in rules.load()[0].values() for r in f} & install.PUBLISHED)


if __name__ == "__main__":
    unittest.main()
