import os
import tempfile
import unittest

from wow_run_reports import logs
from tests.fixture import EPOCH, Log, dungeon, mob, HUNT, TANK


class Folder(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def runs(self, *paths, outside=600, stale=1800):
        visits = []
        for p in paths or logs.log_files(self.dir):
            scan = logs.FileScan(p)
            scan.read()
            visits += scan.visits
        return logs.group_runs(visits, outside, stale)


class Parsing(unittest.TestCase):
    def test_time_uses_the_offset(self):
        ts, local, e = logs.parse_line('01/05/2030 20:00:01.500-5  ZONE_CHANGE,901,"A, B",1\r\n')
        self.assertAlmostEqual(ts, EPOCH + 1.5)
        self.assertEqual(local.hour, 20)
        self.assertEqual(e, ["ZONE_CHANGE", "901", "A, B", "1"])

    def test_other_offsets(self):
        half = logs.parse_stamp("01/05/2030 20:00:00.000+5.5")[0]
        self.assertEqual(half, EPOCH - 10.5 * 3600)

    def test_unreadable_lines(self):
        for bad in ("", "nonsense", "01/05/2030 20:00:01.500-5", "99/99/2030 20:00:01.5-5  X,1"):
            with self.assertRaises(ValueError):
                logs.parse_line(bad)


class Runs(Folder):
    def test_short_trip_outside_is_one_run(self):
        dungeon().save(self.dir)
        run, = self.runs()
        self.assertEqual([v.t1 - v.t0 for v in run.visits], [1200, 700])
        self.assertEqual((run.name, run.encounters, run.raid), ("Test Cavern", 2, False))

    def test_ten_minutes_outside_splits(self):
        Log().enter(0).pull(5).leave(100).enter(699).leave(800).save(self.dir)
        self.assertEqual(len(self.runs()), 1)
        Log().enter(0).pull(5).leave(100).enter(700).leave(800).save(self.dir)
        self.assertEqual(len(self.runs()), 2)

    def test_run_over_two_files(self):
        Log().enter(0).pull(5).leave(100).save(self.dir, "010530_200000")
        Log().enter(400).pull(410).leave(500).save(self.dir, "010530_200640")
        run, = self.runs()
        self.assertEqual((len(run.visits), run.encounters), (2, 2))

    def test_crash_inside_joins_and_leaves_out_the_gap(self):
        Log().enter(0).pull(5).swing(60, mob(), TANK, 5).save(self.dir, "010530_200000")
        Log().enter(1200).swing(1300, mob(), TANK, 5).leave(1400).save(self.dir, "010530_202000")
        run, = self.runs()    # 19 minutes, but there was no zone-out line
        self.assertEqual(sum(v.t1 - v.t0 for v in run.visits), 260)
        self.assertFalse(run.visits[0].clean)

    def test_crash_in_the_same_file(self):
        Log().enter(0).pull(5).swing(60, mob(), TANK, 5).enter(300).leave(400).save(self.dir)
        run, = self.runs()
        self.assertEqual([(v.t1 - v.t0, v.clean) for v in run.visits], [(60, False), (100, True)])

    def test_new_copy_of_the_dungeon_is_a_new_run(self):
        Log().enter(0).swing(5, mob(copy=1), TANK, 5).leave(100).enter(200).swing(210, mob(copy=2), TANK, 5).leave(300).save(self.dir)
        self.assertEqual(len(self.runs()), 2)

    def test_finished(self):
        Log().enter(0).pull(5).leave(100).save(self.dir)
        run, = self.runs()
        self.assertFalse(run.finished(EPOCH + 100 + 599, 600, 1800))
        self.assertTrue(run.finished(EPOCH + 100 + 660, 600, 1800))
        Log().enter(0).pull(5).save(self.dir)
        run, = self.runs()
        self.assertFalse(run.finished(EPOCH + 5 + 1799, 600, 1800))
        self.assertTrue(run.finished(EPOCH + 5 + 1800, 600, 1800))

    def test_raids_are_marked(self):
        Log().enter(0).pull(5, size=20).leave(100).save(self.dir)
        self.assertTrue(self.runs()[0].raid)

    def test_logging_started_inside(self):
        Log().swing(1, mob(), TANK, 5).pull(5).leave(100).save(self.dir)
        run, = self.runs()
        self.assertEqual(run.visits[0].t1 - run.visits[0].t0, 99)

    def test_half_written_line_is_read_later(self):
        path = Log().enter(0).pull(5).save(self.dir, tail="01/05/2030 20:01:40.000-5  ZONE_CHA")
        scan = logs.FileScan(path)
        scan.read()
        self.assertIsNotNone(scan.current)
        with open(path, "ab") as f:
            f.write(b'NGE,0,"Test Fields",0\r\n')
        scan.read()
        self.assertIsNone(scan.current)
        self.assertEqual(scan.visits[0].t1 - scan.visits[0].t0, 100)

    def test_junk_lines_are_counted(self):
        log = Log().enter(0).pull(5)
        log.lines += ["garbage", "\x00\x00\x00"]
        log.leave(100).save(self.dir)
        run, = self.runs()
        bad = [0]
        self.assertEqual(len(list(logs.read_events(run, bad))), 2)
        self.assertEqual(bad, [2])

    def test_file_names(self):
        for n in ("WoWCombatLog-010230_000000.txt", "WoWCombatLog-123129_235959.txt", "WoWCombatLog.txt", "notes.txt"):
            open(os.path.join(self.dir, n), "w").close()
        self.assertEqual([os.path.basename(p) for p in logs.log_files(self.dir)],
                         ["WoWCombatLog-123129_235959.txt", "WoWCombatLog-010230_000000.txt"])
