"""The tray app as the front end of a server: copying logs and the green, yellow or red of the link."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import unittest.mock

from wow_run_reports import cli, client, config, icons, service, tray

TARGET = "me@box:/srv/logs"
NAME = "WoWCombatLog-123026_200000.txt"


class Server:
    """Stands in for ssh and scp: a folder is the server."""

    def __init__(self, folder):
        self.folder, self.up, self.calls, self.clock, self.hang = folder, True, [], 5000, False

    def path(self, remote): return os.path.join(self.folder, os.path.basename(remote))

    def run(self, args, timeout, text=b"", cwd=None, env=None):
        self.calls.append(args)
        if self.hang:
            raise subprocess.TimeoutExpired(args, timeout)
        if not self.up:
            return 255 if args[0] == "ssh" else 1, b"", b"ssh: connect to host box port 22: Connection timed out"
        if args[0] == "scp":
            shutil.copy(args[-2], self.path(args[-1].split(":", 1)[1]))
            return 0, b"", b""
        command = args[-1]
        if command.startswith("mv -f"):
            a, b = command.split("'")[1::2]
            os.replace(self.path(a), self.path(b))
            return 0, b"", b""
        out = f"{self.clock}\n"
        try:
            with open(os.path.join(self.folder, client.STATUS)) as f:
                return 0, (out + f.read()).encode(), b""
        except OSError:
            return 1, out.encode(), b"cat: No such file"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.logs, self.remote, self.data = (os.path.join(self.dir, n) for n in ("logs", "remote", "data"))
        for folder in (self.logs, self.remote, self.data):
            os.makedirs(folder)
        self.server, self.clock = Server(self.remote), 1_000_000.0
        self.settings = {**config.DEFAULTS, "log_dir": self.logs, "data_dir": self.data, "server": TARGET}
        self.client = client.Client(self.settings, now=lambda: self.clock, run=self.server.run, find=lambda name: name)

    def log(self, name=NAME, age=600, text="x"):
        path = os.path.join(self.logs, name)
        with open(path, "w") as f:
            f.write(text)
        os.utime(path, (self.clock - age,) * 2)
        return path

    def says(self, state="watching", headline="watching for finished runs", at=None):
        view = tray.View(state, headline, "Last review: none yet", False, "", False, "Discord bot: connected")
        client.write_status(self.remote, self.server.clock if at is None else at, view, "1.2.3")


class Target(unittest.TestCase):
    def test_what_is_taken(self):
        self.assertEqual(client.parse_target(" me@box.example:/srv/wow logs".replace(" logs", "/logs/")), ("me@box.example", "/srv/wow/logs"))

    def test_nothing_that_could_become_a_command(self):
        for bad in ("box:/srv", "me@box", "me@box:srv", "me@box:/srv/a b", "me@box:/srv/$(x)", "me@box:/srv/a'b", "-oX@box:/srv",
                    "me@-box:/srv", "me@box:/srv;rm"):
            with self.assertRaises(ValueError, msg=bad):
                client.parse_target(bad)

    def test_the_setting_is_checked(self):
        with self.assertRaises(config.ConfigError):
            config.check({**config.DEFAULTS, "server": "nonsense"})


class Copying(Base):
    def test_a_finished_log_is_copied_once(self):
        self.log()
        self.assertEqual(self.client.copy(), 1)
        self.assertEqual(os.listdir(self.remote), [NAME])
        self.assertEqual(self.client.copy(), 0)
        self.assertIn(NAME, self.client.last)
        scp = self.server.calls[0]
        self.assertEqual((scp[0], scp[-1]), ("scp", f"me@box:/srv/logs/{NAME}.part"))
        self.assertIn("BatchMode=yes", scp)

    def test_one_that_grew_is_copied_again(self):
        self.log()
        self.client.copy()
        self.log(text="xy")
        self.assertEqual(self.client.copy(), 1)
        with open(os.path.join(self.remote, NAME)) as f:
            self.assertEqual(f.read(), "xy")

    def test_one_that_is_still_written_waits_unless_asked(self):
        self.log(age=30)
        self.assertEqual(self.client.copy(), 0)
        self.assertEqual(self.client.copy(everything=True), 1)

    def test_old_logs_and_other_files_stay(self):
        self.log(age=4 * 86400)
        self.log("notes.txt")
        self.assertEqual(self.client.copy(), 0)
        self.assertEqual(self.server.calls, [])

    def test_a_copy_that_failed_is_tried_again(self):
        self.log()
        self.server.up = False
        with self.assertLogs("wrr", "WARNING") as logged:
            self.assertEqual(self.client.copy(), 0)
        self.assertNotIn("box", "".join(logged.output))
        self.assertIn(NAME, self.client.copy_trouble)
        self.server.up = True
        self.assertEqual(self.client.copy(), 1)
        self.assertEqual(self.client.copy_trouble, "")

    def test_a_copy_that_hangs_ends(self):
        self.log()
        self.server.hang = True
        with self.assertLogs("wrr", "WARNING"):
            self.assertEqual(self.client.copy(), 0)

    def test_a_missing_folder(self):
        os.rmdir(self.logs)
        self.assertEqual(self.client.copy(), 0)
        self.assertTrue(self.client.folder_missing)

    def test_paused_copies_nothing_but_still_looks(self):
        self.log()
        self.says()
        service.set_paused(self.data, True)
        self.client.look()
        self.assertEqual(os.listdir(self.remote), [client.STATUS])
        self.assertEqual(self.client.link[0], "connected")


class Link(Base):
    def state(self):
        self.client.ask_server()
        return self.client.link

    def test_green(self):
        self.says()
        self.assertEqual(self.state(), ("connected", "connected, the server is watching for finished runs"))
        self.assertEqual(self.client.server_last, "Last review: none yet")

    def test_writing_a_review_is_green(self):
        self.says("writing", "writing the review for Scholomance")
        self.assertEqual(self.state()[0], "connected")

    def test_yellow_for_a_problem_on_the_server(self):
        self.says("problem", "the review for Scholomance is late, see the log")
        self.assertEqual(self.state(), ("warning", "the server says: the review for Scholomance is late, see the log"))

    def test_yellow_when_the_app_on_the_server_stopped(self):
        self.says(at=self.server.clock - client.STALE - 1)
        self.assertEqual(self.state(), ("warning", "the app on the server has stopped"))

    def test_yellow_without_a_status(self):
        self.assertEqual(self.state()[0], "warning")
        with open(os.path.join(self.remote, client.STATUS), "w") as f:
            f.write("{half")
        self.assertEqual(self.state()[0], "warning")

    def test_yellow_for_a_log_that_was_not_copied(self):
        self.says()
        self.client.copy_trouble = f"{NAME} could not be copied to the server"
        self.assertEqual(self.state(), ("warning", self.client.copy_trouble))

    def test_red_without_a_connection(self):
        self.says()
        self.server.up = False
        self.assertEqual(self.state(), ("offline", "can't reach the server"))
        self.server.up, self.server.hang = True, True
        self.assertEqual(self.state()[0], "offline")

    def test_red_without_ssh(self):
        self.client.find = lambda name: None
        self.assertEqual(self.state(), ("offline", client.NO_SSH))

    def test_the_clock_of_the_pc_does_not_matter(self):
        self.clock += 5 * 86400
        self.says()
        self.assertEqual(self.state()[0], "connected")

    def test_what_the_server_says_is_only_text(self):
        self.says("watching", "x\n" * 500)
        self.assertLessEqual(len(self.state()[1]), 140)


class Watching(Base):
    def test_it_looks_copies_and_stops(self):
        self.log()
        self.says()
        turns = []

        def sleep(seconds):
            turns.append(seconds)
            if len(turns) == 3:
                self.client.stopping.set()
        self.client.sleep = sleep
        with self.assertLogs("wrr", "INFO"):
            self.assertFalse(self.client.watch())
        self.assertEqual(sorted(os.listdir(self.remote)), [NAME, client.STATUS])
        self.assertEqual(self.client.link[0], "connected")
        self.assertEqual(sum(1 for c in self.server.calls if c[0] == "scp"), 1)    # one look in three seconds

    def test_copy_now_does_not_wait(self):
        self.log(age=10)
        self.client.next_look = self.clock + 1000
        service.make_request(self.data, "run-now")
        self.client.sleep = lambda seconds: self.client.stopping.set()
        with self.assertLogs("wrr", "INFO"):
            self.client.watch()
        self.assertIn(NAME, os.listdir(self.remote))

    def test_new_settings_restart_it(self):
        self.client.sleep = lambda seconds: service.make_request(self.data, "reload")
        with self.assertLogs("wrr", "INFO"):
            self.assertTrue(self.client.watch())


class Tray(Base):
    def controller(self):
        made = tray.Controller.__new__(tray.Controller)
        made.service, made.crash, made.setting_problem, made.dir = self.client, "", "", self.data
        made.quitting, made.updating, made.bot, made.bot_problem = threading.Event(), "", None, ""
        made.thread = threading.current_thread()
        made.gate = type("Gate", (), {"current": None})()
        made._available = lambda: ""
        return made

    def test_the_icon_follows_the_link(self):
        made = self.controller()
        for link in (("connected", "connected, the server is watching for finished runs"), ("warning", "the server says: x"),
                     ("offline", "can't reach the server")):
            self.client.link = link
            view = made.view()
            self.assertEqual((view.state, view.headline), link)
        texts = [item[0] for item in made.menu(view) if item]
        self.assertIn("Copy logs now", texts)
        self.assertNotIn("Review latest run now", texts)
        self.assertNotIn("Rules folder", texts)

    def test_every_state_has_its_own_picture(self):
        pictures = [icons.draw(state).tobytes() for state in ("watching", "connected", "warning", "offline", "paused", "writing")]
        self.assertEqual(len(set(pictures)), 6)


class Doctor(Base):
    def test_it_checks_the_link_and_nothing_else(self):
        self.says()
        with unittest.mock.patch.object(client, "Client", lambda settings: self.client):
            found = list(cli.server_checks(self.settings))
        self.assertEqual([ok for ok, _ in found], [True, True, True])
        self.server.up = False
        with unittest.mock.patch.object(client, "Client", lambda settings: self.client):
            found = list(cli.server_checks(self.settings))
        self.assertEqual(found[-1][0], False)
        self.assertIn("ssh me@box", found[-1][1])


class Status(Base):
    def test_what_the_server_writes(self):
        self.says(at=12.0)
        with open(os.path.join(self.remote, client.STATUS)) as f:
            said = json.load(f)
        self.assertEqual(said, {"at": 12.0, "version": "1.2.3", "state": "watching", "headline": "watching for finished runs",
                                "last": "Last review: none yet", "bot": "Discord bot: connected"})


if __name__ == "__main__":
    unittest.main()
