"""The history of all runs: the file, the weekly digest, /stats and the copy in an external database."""
import contextlib
import copy
import os
import sqlite3
import unittest

from wow_run_reports import config, facts, history, logs, trends
from tests.fixture import dungeon
from tests.test_logs import Folder

DAY = 86400
URL = "postgresql://wow:secret-word@db.example:5433/runs"


class FakePostgres:
    """Stands in for pg8000 and a server: SQLite behind the same few calls."""

    def __init__(self):
        self.file, self.down, self.asked = None, False, []

    def __call__(self, **how):
        self.asked.append(how)
        if self.down:
            raise OSError("no route to db.example with secret-word")
        return Connection(self.file)

    def rows(self, table):
        with contextlib.closing(sqlite3.connect(self.file)) as db:
            return db.execute(f"select * from {table} order by 1, 2").fetchall()


class Connection:
    def __init__(self, file): self.db = sqlite3.connect(file)
    def cursor(self): return self
    def execute(self, sql, args=()): self.found = self.db.execute(sql.replace("%s", "?"), args)
    def fetchall(self): return self.found.fetchall()
    def commit(self): self.db.commit()
    def close(self): self.db.close()


class Runs(Folder):
    def setUp(self):
        super().setUp()
        dungeon().save(self.dir)
        scan = logs.FileScan(logs.log_files(self.dir)[0])
        scan.read()
        self.first = facts.compute(logs.group_runs(scan.visits, 600, 1800)[0])
        self.data = os.path.join(self.dir, "data")
        self.archive = trends.Archive(self.data)
        self.fix = {"player": "fenna", "fix": "Keep Auto Shot going", "metric": "fenna.casts.auto-shot", "goal": "higher"}

    def later(self, days, shots=1.0, instance=None, **change):
        """The same run some days later."""
        run = copy.deepcopy(self.first)
        run["run_id"], run["ended"], run["started"] = f"{days}-later", self.first["ended"] + days * DAY, self.first["started"] + days * DAY
        run["short_date"], run["date"] = f"Jan {5 + days}", f"Jan {5 + days}, 2030"
        run["facts"]["fenna.casts.auto-shot"]["num"] = round(run["facts"]["fenna.casts.auto-shot"]["num"] * shots)
        run["instance"] = instance or run["instance"]
        run.update(change)
        return run


class Archive(Runs):
    def test_a_run_comes_back_as_it_went_in(self):
        self.archive.add(self.first, [self.fix])
        run, = trends.Archive(self.data).runs()
        self.assertEqual((run["facts"], run["more"], run["fixes"]), (self.first["facts"], self.first["more"], [self.fix]))
        self.assertEqual([(p["key"], p["role"]) for p in run["players"]], [(p["key"], p["role"]) for p in self.first["players"]])
        self.assertEqual((run["dungeon"], run["raid"], run["ended"]), ("Test Cavern", False, self.first["ended"]))

    def test_a_run_that_is_reviewed_again_is_there_once(self):
        self.archive.add(self.first, [self.fix])
        self.archive.add(self.first, [])
        run, = self.archive.runs()
        self.assertEqual(run["fixes"], [])

    def test_only_the_time_asked_for(self):
        self.archive.add(self.first, [])
        self.archive.add(self.later(3), [])
        self.assertEqual([r["run_id"] for r in self.archive.runs(self.first["ended"] + 1)], ["3-later"])
        self.assertEqual([r["run_id"] for r in self.archive.runs(0, self.first["ended"] + 1)], [self.first["run_id"]])

    def test_the_runs_of_the_older_version_are_taken_over(self):
        report = {"players": [{"player": "fenna", "change": [{"todo": "Keep Auto Shot going", "metric": "fenna.casts.auto-shot",
                                                             "goal": "higher"}]}]}
        before = history.record(self.first, report, None)
        now = history.record(self.later(3), report, before)
        history.write_json(history.path(self.data, 901), now)
        with open(os.path.join(self.data, "history", "902.json"), "w") as f:
            f.write("{broken")
        old, new = self.archive.runs()
        self.assertEqual((old["run_id"], new["run_id"]), (self.first["run_id"], "3-later"))
        self.assertEqual((old["instance"], old["raid"], old["facts"]), (901, False, self.first["facts"]))
        self.assertEqual({p["key"]: p["role"] for p in old["players"]}, {p["key"]: p["role"] for p in self.first["players"]})
        self.assertEqual(old["fixes"][0]["fix"], "Keep Auto Shot going")
        self.assertEqual(old["ended"], self.first["started"])    # from the id
        self.assertTrue(DAY < new["ended"] - old["ended"] < 4 * DAY)    # noon of its day, without a time in the id
        self.archive.add(self.later(5), [])
        self.assertEqual(len(trends.Archive(self.data).runs()), 3)    # only taken over once


class Numbers(Runs):
    def test_a_fix_is_followed_in_the_same_dungeon_only(self):
        self.archive.add(self.first, [self.fix])
        self.archive.add(self.later(2, shots=3, instance=777, dungeon="Other Place"), [])
        earlier, runs = self.archive.runs(0, self.first["ended"] + 1), self.archive.runs(self.first["ended"] + 1)
        self.assertEqual(trends.follow_ups(earlier, runs), [])
        self.archive.add(self.later(3, shots=3), [self.fix])
        self.archive.add(self.later(4, shots=0.5), [])
        found, = trends.follow_ups(earlier, self.archive.runs(self.first["ended"] + 1))
        self.assertEqual((found["player"], found["dungeon"], found["since"], found["result"]), ("Fenna", "Test Cavern", "Jan 5", "Worse"))
        self.assertEqual(trends.follow_ups(earlier, self.archive.runs(self.first["ended"] + 1), "brakka"), [])

    def test_the_digest(self):
        self.archive.add(self.first, [self.fix])
        end = trends.week_end(self.first["ended"] + 3 * DAY)
        self.assertEqual(trends.digest(self.archive, end + 14 * DAY), "")    # nobody played
        text = trends.digest(self.archive, end)
        self.assertIn("**The week in runs, ", text)
        self.assertIn("1 run and 0.5 hours inside: 1 boss killed, 2 wipes, 6 deaths, 50% of enemy spell casts stopped.", text)
        self.assertNotIn("The week before", text)
        self.assertNotIn("/stats", text)
        week = trends.week_end(self.first["ended"] + 10 * DAY)
        self.archive.add(self.later((week - DAY - self.first["ended"]) / DAY, shots=3), [])
        text = trends.digest(self.archive, week, commands=True)
        self.assertIn("The week before: 1 run: 1 boss killed", text)
        self.assertIn("**Fixes that are working**\n- Fenna in Test Cavern: Keep Auto Shot going (30 (", text)
        self.assertTrue(text.endswith("For more, use /stats."))

    def test_the_week_starts_on_monday_morning(self):
        for hours in range(0, 24 * 15, 5):
            now = self.first["ended"] + hours * 3600
            end = trends.week_end(now)
            start = trends.datetime.fromtimestamp(end)
            self.assertEqual((start.weekday(), start.hour, start.minute), (0, 0, 0))
            self.assertTrue(9 * 3600 <= now - end < 7 * DAY + 10 * 3600 + 1, hours)

    def test_stats(self):
        now = self.first["ended"] + 5 * DAY
        self.assertEqual(trends.stats(self.archive, now), trends.NO_RUNS)
        self.archive.add(self.first, [self.fix])
        self.archive.add(self.later(3, shots=3), [])
        text = trends.stats(self.archive, now)
        self.assertIn("**The last 30 days**\n2 runs and 1.1 hours inside: 2 bosses killed, 4 wipes, 12 deaths", text)
        self.assertIn("Fenna      2       4    2.0                 68%", text)
        self.assertIn("Oswin      2       4    2.0\n", text)    # the healer has no share of the damage
        self.assertIn("Fixes that are working", text)
        text = trends.stats(self.archive, now, " FEN ")
        self.assertIn("**Fenna, the last 2 runs**\n- Jan 8, Test Cavern, 68.0% of the damage, 2 deaths\n- Jan 5, Test Cavern", text)
        self.assertIn("Keep Auto Shot going", text)
        self.assertIn("No fixes to follow up yet", trends.stats(self.archive, now, "oswin"))
        self.assertEqual(trends.stats(self.archive, now, "@everyone **x**"), "I don't have runs for everyone x. I know: Brakka, Fenna, Oswin.")
        self.assertIn("Nobody has played in the last 30 days. The latest run on record is from Jan 8, 2030.",
                      trends.stats(self.archive, now + 60 * DAY))

    def test_text_from_a_review_cannot_do_anything_in_discord(self):
        fix = {**self.fix, "fix": "@everyone see [this](https://bad.example/x) **now** <@123> `code`\n# big " + "long " * 80}
        self.archive.add(self.first, [fix])
        self.archive.add(self.later(3, shots=3), [])
        text = trends.stats(self.archive, self.first["ended"] + 5 * DAY)
        line = next(x for x in text.split("\n") if "everyone" in x)
        for bad in ("@", "http", "<", "`", "[", "#"):
            self.assertNotIn(bad, line)
        self.assertNotIn("**now", line)
        self.assertLess(len(text), 1900)

    def test_a_message_always_fits(self):
        for n in range(40):
            run = self.later(n / 10)
            run["players"] = [{**p, "key": f"{p['key']}{n}", "name": f"{p['name']}{'x' * 30}{n}"} for p in run["players"]]
            self.archive.add(run, [])
        self.assertLess(len(trends.stats(self.archive, self.first["ended"] + 5 * DAY)), 1901)


class Postgres(Runs):
    def setUp(self):
        super().setUp()
        self.server = FakePostgres()
        self.server.file = os.path.join(self.dir, "server.db")
        self.archive = trends.Archive(self.data, URL, self.server)

    def test_the_address(self):
        self.assertEqual(trends.parse_url(URL), {"user": "wow", "password": "secret-word", "host": "db.example", "port": 5433,
                                                 "database": "runs", "sslmode": "disable"})
        found = trends.parse_url("postgres://w%40x:p%2Fq@[::1]/runs?sslmode=require")
        self.assertEqual((found["user"], found["password"], found["host"], found["port"], found["sslmode"]),
                         ("w@x", "p/q", "::1", 5432, "require"))
        for bad in ("mysql://a:secret@h/d", "postgresql://h/d", "postgresql://a:secret@h", "postgresql://a:secret@h:port/d",
                    "postgresql://a:secret@h/d?sslmode=maybe", "secret"):
            with self.assertRaises(ValueError) as e:
                trends.parse_url(bad)
            self.assertNotIn("secret", str(e.exception))

    def test_the_runs_live_in_the_database_and_nowhere_else(self):
        self.assertTrue(self.archive.add(self.first, [self.fix]))
        self.assertTrue(self.archive.add(self.later(3, shots=3), []))
        self.assertEqual(self.server.asked[0], trends.parse_url(URL))
        self.assertEqual(os.listdir(self.data) if os.path.isdir(self.data) else [], [])    # no file of our own
        self.assertEqual([r[0] for r in self.server.rows("wow_runs")], ["3-later", self.first["run_id"]])
        self.assertEqual(len(self.server.rows("wow_facts")), 2 * (len(self.first["facts"]) + len(self.first["more"])))
        self.assertEqual(self.server.rows("wow_fixes"), [(self.first["run_id"], 0, *self.fix.values())])
        other = trends.Archive(self.data, URL, self.server)    # after a restart, or on another machine
        self.assertEqual(other.count(), 2)
        self.assertEqual(other.runs()[0]["facts"], self.first["facts"])
        self.assertIn("Fixes that are working", trends.stats(other, self.first["ended"] + 5 * DAY))

    def test_a_run_waits_while_the_database_is_away(self):
        self.server.down = True
        self.assertFalse(self.archive.add(self.first, [self.fix]))
        self.assertFalse(self.archive.add(self.later(3), []))
        for use in (self.archive.count, self.archive.runs, self.archive.send_waiting):
            with self.assertRaises(trends.Unreachable) as e:
                use()
            self.assertEqual(str(e.exception), "OSError")    # nothing of the address
        self.assertEqual(len(os.listdir(os.path.join(self.data, "history-waiting"))), 2)
        self.server.down = False
        self.assertEqual(trends.Archive(self.data, URL, self.server).send_waiting(), 2)
        self.assertEqual(self.archive.send_waiting(), 0)
        old, new = self.archive.runs()
        self.assertEqual((old["facts"], old["more"], old["fixes"], new["run_id"]), (self.first["facts"], self.first["more"], [self.fix], "3-later"))
        self.assertEqual(os.listdir(os.path.join(self.data, "history-waiting")), [])

    def test_a_broken_waiting_file_is_dropped(self):
        os.makedirs(os.path.join(self.data, "history-waiting"))
        with open(os.path.join(self.data, "history-waiting", "x.json"), "w") as f:
            f.write("{")
        with self.assertLogs("wrr", "WARNING"):
            self.assertEqual(self.archive.send_waiting(), 1)
        self.assertEqual((self.archive.count(), os.listdir(os.path.join(self.data, "history-waiting"))), (0, []))

    def test_the_file_of_someone_without_a_database_fails_loudly(self):
        os.makedirs(os.path.join(self.data, "history.db"))    # a folder where the file should be
        with self.assertRaises(trends.Unreachable):
            trends.Archive(self.data).add(self.first, [])

    def test_settings(self):
        with self.assertRaises(config.ConfigError) as e:
            config.check({**config.DEFAULTS, "database_url": "postgresql://a:secret@h"})
        self.assertNotIn("secret", str(e.exception))
        with self.assertRaises(config.ConfigError):
            config.check({**config.DEFAULTS, "weekly_digest": "yes"})
        self.assertEqual(config.check({**config.DEFAULTS, "database_url": f" {URL} "})["database_url"], URL)


if __name__ == "__main__":
    unittest.main()
