"""Reading combat log files and finding dungeon and raid runs in them.

Log files are only ever opened for reading.
"""
import csv
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

LOG_NAME = re.compile(r"^WoWCombatLog-(\d{6})_(\d{6})\.txt$", re.I)
STAMP = re.compile(r"^(\d+/\d+/\d{4} \d+:\d\d:\d\d(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?$")
# Difficulty ids the game uses for raids. Group size above five also means a raid.
RAID_DIFFICULTIES = {3, 4, 5, 6, 7, 9, 14, 15, 16, 17, 18, 33, 148, 151, 175, 176, 193, 194}
CONTINENTS = {0, 1}    # a boss out in the world has the id of its continent
MARKERS = (b"  ZONE_CHANGE,", b"  ENCOUNTER_START,", b"  COMBAT_LOG_VERSION,")


def parse_stamp(text):
    """'12/26/2026 10:52:15.042-5' -> (UTC seconds, local wall clock datetime)."""
    m = STAMP.match(text)
    if not m:
        raise ValueError("bad timestamp")
    fmt = "%m/%d/%Y %H:%M:%S.%f" if "." in m[1] else "%m/%d/%Y %H:%M:%S"
    local = datetime.strptime(m[1], fmt)
    if m[2] is None:
        return local.timestamp(), local
    utc = local - timedelta(hours=float(m[2]))
    return utc.replace(tzinfo=timezone.utc).timestamp(), local


def parse_line(raw):
    """One raw log line -> (UTC seconds, local datetime, fields). Raises ValueError if unreadable."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    stamp, sep, rest = text.rstrip("\r\n").partition("  ")
    if not sep or not rest:
        raise ValueError("no event on line")
    ts, local = parse_stamp(stamp)
    try:
        fields = next(csv.reader([rest]))
    except (csv.Error, StopIteration) as e:
        raise ValueError("bad fields") from e
    return ts, local, fields


@dataclass
class Visit:
    """A stretch of one log file spent inside one instance."""
    instance: int
    name: str
    file: str
    start: int            # byte offsets into the file
    end: int
    t0: float             # UTC seconds
    t1: float
    clean: bool = False   # a zone-out line was seen
    copy: str = ""        # the game's id for this copy of the instance, from creature ids
    encounters: int = 0
    raid: bool = False


@dataclass
class Run:
    visits: list = field(default_factory=list)

    @property
    def instance(self): return self.visits[0].instance
    @property
    def name(self): return next((v.name for v in self.visits if v.name), f"Instance {self.instance}")
    @property
    def id(self): return f"{self.instance}-{int(self.visits[0].t0)}"
    @property
    def end(self): return self.visits[-1].t1
    @property
    def encounters(self): return sum(v.encounters for v in self.visits)
    @property
    def raid(self): return any(v.raid for v in self.visits)
    @property
    def world_boss(self): return self.raid and self.instance in CONTINENTS

    def finished(self, now, outside, stale):
        # The extra minute covers the game writing a re-entry to disk a little late.
        return now - self.end >= (outside + 60 if self.visits[-1].clean else stale)

    def to_dict(self): return [asdict(v) for v in self.visits]
    @classmethod
    def from_dict(cls, data): return cls([Visit(**v) for v in data])


class FileScan:
    """Follows one log file and records the visits in it. Call read() again to pick up new lines."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.last_ts = None
        self.visits = []
        self.current = None
        self._first = None    # (offset, ts) of the first line since the last zone marker
        self._zoned = False

    def read(self):
        with open(self.path, "rb") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() < self.offset:    # replaced by a shorter file
                self.__init__(self.path)
            f.seek(self.offset)
            while True:
                line = f.readline()
                if not line.endswith(b"\n"):    # end of file, or a half-written last line
                    break
                self._line(line, self.offset)
                self.offset += len(line)
        if self.current:
            self.current.end, self.current.t1 = self.offset, self.last_ts

    def _line(self, line, pos):
        stamp, _, rest = line.partition(b"  ")
        try:
            ts = parse_stamp(stamp.decode("ascii", "replace"))[0]
        except ValueError:
            return
        if self._first is None:
            self._first = (pos, ts)
        head = b"  " + rest[:24]
        if head.startswith(MARKERS):
            try:
                self._marker(parse_line(line)[2], pos, ts)
            except (ValueError, IndexError):
                pass
        cur = self.current
        if cur and not cur.copy:
            m = re.search(rb"Creature-0-\d+-%d-(\d+)-" % cur.instance, line)
            if m:
                cur.copy = m[1].decode()
        self.last_ts = ts

    def _close(self, pos, ts, clean):
        if self.current:
            self.current.end, self.current.t1, self.current.clean = pos, ts, clean
            self.current = None

    def _open(self, instance, name, pos, ts, raid=False):
        self.current = Visit(instance, name, self.path, pos, pos, ts, ts, raid=raid)
        self.visits.append(self.current)

    def _marker(self, e, pos, ts):
        if e[0] == "COMBAT_LOG_VERSION":
            # Logging restarted without a zone-out line: the game crashed or was reloaded.
            self._close(pos, self.last_ts, False)
            self._first, self._zoned = (pos, ts), False
        elif e[0] == "ZONE_CHANGE":
            instance, difficulty = int(e[1]), int(e[3])
            inside = instance != 0 and difficulty != 0
            self._zoned = True
            if self.current and inside and self.current.instance == instance:
                return
            self._close(pos, ts, True)
            if inside:
                self._open(instance, e[2], pos, ts, difficulty in RAID_DIFFICULTIES)
        elif e[0] == "ENCOUNTER_START":
            instance = int(e[5])
            if self.current is None or self.current.instance != instance:
                # Logging was switched on after entering, so there is no zone line.
                start = (pos, ts) if self._zoned else self._first
                self._close(pos, ts, True)
                self._open(instance, "", *start)
            self.current.encounters += 1
            if int(e[4]) > 5 or int(e[3]) in RAID_DIFFICULTIES:
                self.current.raid = True


def log_files(folder):
    """Combat logs in a folder, oldest first by the time in the file name."""
    found = []
    for name in os.listdir(folder):
        m = LOG_NAME.match(name)
        if m:
            d, t = m.groups()
            found.append(((d[4:], d[:4], t), os.path.join(folder, name)))
    return [path for _, path in sorted(found)]


def group_runs(visits, outside, stale):
    """Join visits to the same instance into runs."""
    runs, latest = [], {}
    for v in sorted(visits, key=lambda v: v.t0):
        run = latest.get(v.instance)
        if run:
            last = run.visits[-1]
            # After a crash there is no zone-out line, so allow the longer limit.
            limit = outside if last.clean else stale
            same_copy = not (last.copy and v.copy) or last.copy == v.copy
            if v.t0 - last.t1 < limit and same_copy:
                run.visits.append(v)
                continue
        run = latest[v.instance] = Run([v])
        runs.append(run)
    return sorted(runs, key=lambda r: r.end)


def read_events(run, bad=None):
    """Yield (visit, ts, local, fields) for every readable line of a run. bad[0] counts the others."""
    for v in run.visits:
        with open(v.file, "rb") as f:
            f.seek(v.start)
            pos = v.start
            while pos < v.end:
                line = f.readline()
                if not line.endswith(b"\n"):
                    break
                pos += len(line)
                try:
                    ts, local, e = parse_line(line)
                except ValueError:
                    if bad is not None and line.strip():
                        bad[0] += 1
                    continue
                yield v, ts, local, e
