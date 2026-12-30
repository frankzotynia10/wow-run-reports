"""The tray app, its settings, updates and the installer's work, without a screen, Windows or the internet."""
import hashlib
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

    def test_a_rule_can_move_to_another_file(self):
        self.own("druid.md", GOOD.split("## bear-roar")[0])
        files, problems = rules.load()
        self.assertEqual((problems, [r["id"] for r in files["druid"]], [r["id"] for r in files["druid-bear"]]),
                         ([], ["bear-swipe"], ["bear-roar"]))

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
        self.crash, self.go_on = None, threading.Event()

    def watch(self, restart):
        while not self.stopping.wait(0.01):
            if self.crash:
                raise self.crash
            if self.go_on.is_set():
                return True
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
        self.assertIn("Last report: none yet", self.items())
        s.state["last"] = {"what": "posted", "name": "Test Cavern", "at": time.mktime((2030, 1, 5, 21, 7, 0, 0, 0, -1))}
        self.assertIn("Last report: posted, Test Cavern, Jan 05 21:07", self.items())
        self.app.toggle_pause()
        self.assertEqual(self.app.view().state, "paused")
        self.assertIn("Resume", self.items())
        self.app.gate.enter({"name": "Test Cavern"})
        self.assertEqual((self.app.view().state, self.app.view().headline), ("writing", "writing the report of Test Cavern"))
        self.app.gate.leave()
        s.state["queue"] = [{"name": "Test Cavern", "told": True}]
        self.assertEqual(self.app.view().state, "problem")
        s.state["queue"] = []
        s.folder_missing = True
        self.assertIn("log folder", self.app.view().headline)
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

    def test_no_webhook_is_a_problem(self):
        config.save(config.DEFAULTS)
        self.run_it()
        self.assertIn("webhook", self.app.view().headline)

    def test_new_settings_are_used(self):
        self.run_it()
        elsewhere = os.path.join(self.dir, "elsewhere")
        config.save({**config.read(), "claude_model": "x", "data_dir": elsewhere})
        self.made[0].go_on.set()
        self.until(lambda: len(self.made) == 2, "the restart")
        self.assertEqual((self.made[1].settings["claude_model"], self.app.dir), ("x", elsewhere))
        old = service.Lock(self.data)
        self.assertTrue(old.take())
        old.release()
        self.assertFalse(service.Lock(elsewhere).take())

    def test_menu_actions(self):
        with mock.patch.object(desktop, "open_path") as opened:
            self.app.open_rules()
            self.app.open_log()
        self.assertEqual([c.args[0] for c in opened.call_args_list], [rules.OWN, os.path.join(self.data, "wrr.log")])
        self.app.open_settings()
        self.app.open_settings()
        self.assertEqual(self.launched, [("settings",)])    # one window at a time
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
        self.assertIn("newest", self.said.pop())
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
        self.assertIsNone(self.items()["Update available: 99.0.0 (after this report)"])
        self.app.gate.leave()
        again = tray.Controller(self.app.lock, self.said.append)    # known right after a restart
        self.assertEqual(again._available(), "99.0.0")

    def test_damaged_update_file(self):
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
        self.until(lambda: "after this report" in self.app.updating, "the wait")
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
            self.assertIn("did not work", self.said.pop())
            self.assertEqual((self.app.updating, self.app.gate.enter(None)), ("", True))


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
            def stop(self): self.done.set()

            def run(self, setup):
                thread = threading.Thread(target=setup, args=(self,))
                thread.start()
                test.until(lambda: self.visible and self.icon == "watching", "the icon")
                texts = {i.text: i for i in self.menu.items if i != "-"}
                shown.append(texts)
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
        with mock.patch.dict(sys.modules, {"pystray": fake, "wow_run_reports.icons": icons}), \
                mock.patch.object(sys.modules["wow_run_reports"], "icons", icons, create=True), \
                mock.patch.object(update, "newer", return_value=""):
            tray.run(self.app.lock)
        self.assertFalse(self.app.thread.is_alive())
        self.assertTrue(shown[0]["Watching for finished runs"].default)
        self.assertIn("That did not work. The reason is in the log.", shown)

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
            self.assertEqual(cli.main(["stop", "--wait", "1"]), 1)
        lock.release()


class Settings(Home):
    def test_saving(self):
        config.save({**config.DEFAULTS, "outside_minutes": 7})
        self.assertIn("log folder", settings.apply("/no/such/folder", URL, "", True))
        self.assertIn("webhook", settings.apply(self.dir, "", "", True))
        wrong = settings.apply(self.dir, "https://example.com/webhooks/very-secret", "", True)
        self.assertIn("not a Discord webhook", wrong)
        self.assertNotIn("secret", wrong)
        self.assertEqual((self.sign_in, config.read()["log_dir"]), ([], config.DEFAULTS["log_dir"]))
        self.assertEqual(settings.apply(f' "{self.dir}" ', f" {URL} ", " opus ", False), "")
        found = config.load()
        self.assertEqual((found["discord_webhook_url"], found["claude_model"], found["outside_minutes"], self.sign_in),
                         (URL, "opus", 7, [False]))
        self.assertTrue(service.clear_request(self.data, "reload"))
        self.assertEqual(settings.apply(self.dir, "", "", True), "")    # empty keeps the address
        self.assertEqual(config.load()["discord_webhook_url"], URL)

    def test_a_broken_file_is_replaced(self):
        self.write(self.config, '{"discord_webhook_url": "%s' % URL)
        data, problem = settings.current()
        self.assertEqual(data, config.DEFAULTS)
        self.assertNotIn("secret", problem)
        self.assertEqual(settings.apply(self.dir, URL, "", True), "")
        self.assertEqual(config.load()["log_dir"], self.dir.replace("\\", "/"))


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

    def test_redirects_stay_on_https(self):
        with self.assertRaises(urllib.error.URLError):
            update._HttpsOnly().redirect_request(None, None, 302, "", {}, "http://example.com/x")

    def test_nothing_but_a_plain_agent_is_sent(self):
        with mock.patch("urllib.request.OpenerDirector.open") as opened:
            update._open(update.LATEST)
        self.assertEqual(opened.call_args.args[0].header_items(), [("User-agent", "wow-run-reports")])


class Installing(Home):
    def setUp(self):
        super().setUp()
        self.answers = os.path.join(self.dir, "answers.txt")

    def set_up(self, checks=lambda: ["ok      fine"], sleep=None, **answers):
        self.write(self.answers, "\ufeff" + "".join(f"{k}={v}\r\n" for k, v in answers.items()))
        return install.run(self.answers, checks, sleep), self.read(self.answers)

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
        with mock.patch.object(install, "set_up", side_effect=RuntimeError(URL)):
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
        self.assertIn("Stream Deck", text)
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
        self.assertIn("did not stop", text)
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

    def test_the_rules_published_before_are_not_the_current_ones(self):
        self.assertFalse({install.fingerprint(r) for f in rules.load()[0].values() for r in f} & install.PUBLISHED)


if __name__ == "__main__":
    unittest.main()
