"""Every reviewed run, kept in one SQLite file, and what many runs together show: the weekly digest and /stats.

history.py keeps only the latest run of a dungeon and the one before it, for the review. This keeps them all. Nothing here
asks Claude: every number comes straight from the stored facts, and a fix is followed up the way the review does it.
"""
import contextlib
import hashlib
import logging
import os
import re
import sqlite3
import urllib.parse
from datetime import datetime, timedelta

from . import history
from .facts import number, percent, plural

log = logging.getLogger("wrr")
DAY = 86400
WEEK = 7 * DAY
RECENT = 30              # days that /stats looks back
LOOK_BACK = 90           # days in which a fix still counts as given
TABLE_RUNS = 5           # columns of the table in the review
PLAYER_RUNS = 8          # runs in /stats for one player
MOST_FIXES = 4           # lines in each list of fixes
MOST_PLAYERS = 12        # rows in the table of /stats
LIMIT = 1900             # characters in one Discord message
POST_HOUR = 9            # the digest is due on Monday at this hour, local time
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
SCHEMA = """
create table runs (run_id text primary key, instance integer, dungeon text, raid integer, started real, ended real,
                   date text, short_date text, mirrored integer default 0);
create table meta (key text primary key, value text);
create table players (run_id text, key text, name text, class text, spec text, role text, primary key (run_id, key));
create table facts (run_id text, id text, num real, kind text, text text, label text, rest integer,
                    primary key (run_id, id));
create table fixes (run_id text, player text, fix text, metric text, goal text);
create index runs_ended on runs (ended);
create index facts_id on facts (id);
"""
# The same tables in an external PostgreSQL database, under names that can share a database with other things.
TABLES = ("wow_runs", "wow_players", "wow_facts", "wow_fixes")
MIRROR_SCHEMA = (
    "create table if not exists wow_runs (run_id text primary key, instance integer, dungeon text, raid integer, "
    "started double precision, ended double precision, date text, short_date text)",
    "create table if not exists wow_players (run_id text, key text, name text, class text, spec text, role text, "
    "primary key (run_id, key))",
    "create table if not exists wow_facts (run_id text, id text, num double precision, kind text, text text, label text, "
    "rest integer, primary key (run_id, id))",
    "create table if not exists wow_fixes (run_id text, player text, fix text, metric text, goal text)",
    "create index if not exists wow_runs_ended on wow_runs (ended)",
    "create index if not exists wow_facts_id on wow_facts (id)",
    "create index if not exists wow_fixes_run on wow_fixes (run_id)",
)
ROWS = 200               # in one insert
CONNECT = 15             # seconds
BAD_URL = "database_url must look like postgresql://user:password@host:5432/database"
NO_RUNS = "I don't have any runs on record yet. They're kept from the first review after this update."


class Archive:
    """One connection per call, so the watcher and the bot can both use it from their own threads."""

    def __init__(self, data_dir):
        self.file = os.path.join(data_dir, "history.db")
        self.old = os.path.join(data_dir, "history")
        self.checked = False

    @contextlib.contextmanager
    def _open(self):
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        db = sqlite3.connect(self.file, timeout=30)
        try:
            with db:    # one transaction
                if not self.checked:
                    if not db.execute("pragma user_version").fetchone()[0]:
                        db.executescript(SCHEMA)
                        db.execute("pragma user_version = 1")
                        self._adopt(db)
                    self.checked = True
                yield db
        finally:
            db.close()

    def _adopt(self, db):
        """The first time: the runs that history.py still has."""
        for name in sorted(os.listdir(self.old)) if os.path.isdir(self.old) else []:
            try:
                stored = history.read_json(os.path.join(self.old, name))
                for record in (stored.get("prior"), stored):
                    if record and record.get("facts") and record.get("players"):
                        self._put(db, _from_record(record, int(name.split(".")[0])), record.get("fixes") or [])
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                log.warning("history: an older run could not be taken over (%s)", type(e).__name__)

    @staticmethod
    def _put(db, data, fixes):
        id = data["run_id"]
        for table in ("runs", "players", "facts", "fixes"):
            db.execute(f"delete from {table} where run_id = ?", (id,))    # the same run can be reviewed again
        db.execute("insert into runs values (?, ?, ?, ?, ?, ?, ?, ?, 0)", _run_row(data))
        db.executemany("insert into players values (?, ?, ?, ?, ?, ?)", _player_rows(data))
        db.executemany("insert into facts values (?, ?, ?, ?, ?, ?, ?)", _fact_rows(data))
        db.executemany("insert into fixes values (?, ?, ?, ?, ?)", _fix_rows(id, fixes))

    def add(self, data, fixes):
        """data: the facts of a run, as facts.compute() made them. fixes: as history.record() lists them."""
        with self._open() as db:
            self._put(db, data, fixes)

    def runs(self, since=0, until=float("inf")):
        """The runs that ended in that time, oldest first, in the shape history.py works with."""
        with self._open() as db:
            return self._load(db, "ended >= ? and ended < ?", (since, until))

    @staticmethod
    def _load(db, where, args=()):
        runs = {r[0]: {"run_id": r[0], "instance": r[1], "dungeon": r[2], "raid": bool(r[3]), "started": r[4], "ended": r[5],
                       "date": r[6], "short_date": r[7], "players": [], "facts": {}, "more": {}, "fixes": []}
                for r in db.execute(f"select * from runs where {where} order by ended, run_id", args)}
        inside = f"run_id in (select run_id from runs where {where})"
        for id, *p in db.execute(f"select * from players where {inside} order by rowid", args):
            runs[id]["players"].append(dict(zip(("key", "name", "class", "spec", "role"), p)))
        for id, k, num, kind, text, label, rest in db.execute(f"select * from facts where {inside}", args):
            if num is not None and kind == "count" and num == int(num):
                num = int(num)
            runs[id]["more" if rest else "facts"][k] = {"text": text, "label": label, "num": num, "kind": kind}
        for id, *f in db.execute(f"select * from fixes where {inside} order by rowid", args):
            runs[id]["fixes"].append(dict(zip(("player", "fix", "metric", "goal"), f)))
        return list(runs.values())

    # the copy in an external database

    def waiting(self, target, most=20):
        """Runs that the external database does not have yet. target: which database that is; a new one gets them all."""
        with self._open() as db:
            if db.execute("select value from meta where key = 'mirror'").fetchone() != (target,):
                db.execute("update runs set mirrored = 0")
                db.execute("insert or replace into meta values ('mirror', ?)", (target,))
            return self._load(db, f"mirrored = 0 and run_id in (select run_id from runs where mirrored = 0 "
                                  f"order by ended limit {int(most)})")

    def sent(self, runs):
        with self._open() as db:
            db.executemany("update runs set mirrored = 1 where run_id = ?", [(r["run_id"],) for r in runs])


def _run_row(data):
    return (data["run_id"], int(data["instance"]), data["dungeon"], int(bool(data.get("raid"))), data["started"], data["ended"],
            data["date"], data["short_date"])


def _player_rows(data):
    return [(data["run_id"], p["key"], p["name"], p["class"], p["spec"], p.get("role") or "damage") for p in data["players"]]


def _fact_rows(data):
    return [(data["run_id"], k, f["num"], f["kind"], f["text"], f["label"], rest)
            for rest, group in ((0, data["facts"]), (1, data.get("more") or {})) for k, f in group.items()]


def _fix_rows(id, fixes): return [(id, f["player"], f["fix"], f["metric"], f["goal"]) for f in fixes]


def parse_url(url):
    """What pg8000 needs to connect. Raises ValueError with a text that never holds the address or the password."""
    try:
        u = urllib.parse.urlsplit(url.strip())
        port, options = u.port or 5432, dict(urllib.parse.parse_qsl(u.query))
    except ValueError:
        raise ValueError(BAD_URL) from None
    if u.scheme not in ("postgresql", "postgres") or not u.hostname or not u.username or len(u.path) < 2:
        raise ValueError(BAD_URL)
    mode = options.get("sslmode", "disable")
    if mode not in ("disable", "require", "verify-full"):
        raise ValueError("sslmode in database_url must be disable, require or verify-full")
    unquote = urllib.parse.unquote
    return {"user": unquote(u.username), "password": unquote(u.password or ""), "host": u.hostname, "port": port,
            "database": unquote(u.path[1:]), "sslmode": mode}


def _connect(user, password, host, port, database, sslmode):
    import pg8000.dbapi
    context = None
    if sslmode != "disable":
        import ssl
        context = ssl.create_default_context()
        if sslmode == "require":    # encrypted, but any certificate will do, as with libpq
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
    return pg8000.dbapi.connect(user=user, password=password, host=host, port=port, database=database, ssl_context=context,
                                timeout=CONNECT)


class Mirror:
    """A copy of every run in a PostgreSQL database, for whatever else wants to read them. The app itself never reads it."""

    def __init__(self, url, connect=_connect):
        self.settings, self.connect = parse_url(url), connect
        self.target = hashlib.sha256(url.strip().encode()).hexdigest()[:16]

    @contextlib.contextmanager
    def _open(self):
        db = self.connect(**self.settings)
        try:
            cursor = db.cursor()
            for statement in MIRROR_SCHEMA:
                cursor.execute(statement)
            yield cursor
            db.commit()
        finally:
            db.close()

    def check(self):
        with self._open() as cursor:
            cursor.execute("select count(*) from wow_runs")
            return cursor.fetchone()[0]

    def push(self, runs):
        with self._open() as cursor:
            for r in runs:
                for table in TABLES:
                    cursor.execute(f"delete from {table} where run_id = %s", (r["run_id"],))
                for table, rows in (("wow_runs", [_run_row(r)]), ("wow_players", _player_rows(r)),
                                    ("wow_facts", _fact_rows(r)), ("wow_fixes", _fix_rows(r["run_id"], r["fixes"]))):
                    for i in range(0, len(rows), ROWS):
                        part = rows[i:i + ROWS]
                        one = "(" + ", ".join(["%s"] * len(part[0])) + ")"
                        cursor.execute(f"insert into {table} values " + ", ".join([one] * len(part)),
                                       [value for row in part for value in row])


def _from_record(record, instance):
    month, day, year = re.fullmatch(r"(\w{3})\w* (\d+), (\d+)", record["date"]).groups()
    at = datetime(int(year), MONTHS.index(month.lower()) + 1, int(day), 12).timestamp()
    start = re.fullmatch(r"\d+-(\d{9,10})", str(record["run_id"]))    # the id of a run ends in the time it started
    if start and abs(int(start[1]) - at) < 2 * DAY:
        at = float(start[1])
    role = lambda p: "tank" if p["key"] == record.get("tank") else "healer" if p["key"] == record.get("healer") else "damage"
    return {**record, "instance": instance, "started": at, "ended": at, "raid": "run.tanks" in record["facts"],
            "players": [{**p, "role": role(p)} for p in record["players"]]}


# what many runs show

def _num(run, id): return (run["facts"].get(id) or {}).get("num") or 0


def totals(runs):
    casts = sum(_num(r, "run.enemy_casts") for r in runs)
    stopped = sum(_num(r, "run.enemy_casts_confirmed") + _num(r, "run.enemy_casts_inferred") for r in runs)
    return {"runs": len(runs), "raids": sum(r["raid"] for r in runs), "hours": sum(_num(r, "run.minutes") for r in runs) / 60,
            "killed": sum(_num(r, "run.bosses_killed") for r in runs), "wipes": sum(_num(r, "run.wipes") for r in runs),
            "deaths": sum(_num(r, "run.deaths") for r in runs), "stopped": stopped / casts if casts else None}


def _sentence(t, hours=True):
    kinds = ""
    if t["raids"] and t["raids"] < t["runs"]:
        kinds = f" ({plural(t['runs'] - t['raids'], 'dungeon run')} and {plural(t['raids'], 'raid')})"
    elif t["raids"]:
        kinds = " (all raids)" if t["runs"] > 1 else " (a raid)"
    text = plural(t["runs"], "run") + kinds
    if hours:
        text += f" and {t['hours']:.1f} hours inside".replace(" 1.0 hours", " 1 hour").replace(".0 hours", " hours")
    text += f": {plural(t['killed'], 'boss', 'bosses')} killed, {plural(t['wipes'], 'wipe')}, {plural(t['deaths'], 'death')}"
    if t["stopped"] is not None:
        text += f", {percent(t['stopped'])} of enemy spell casts stopped"
    return text + "."


def follow_ups(earlier, runs, player=None):
    """How the fixes of earlier reviews are going, for the runs given. One line per player, dungeon and measure.

    A fix is only followed within the same dungeon or raid, like in the review, because the numbers of two different places
    say little about each other. It is measured from the first run in which it was given to the latest run.
    """
    out, done = [], set()
    everything = earlier + runs
    for now in reversed(runs):
        before = [r for r in everything if r["instance"] == now["instance"] and r["ended"] < now["ended"]]
        here = {p["key"]: p["name"] for p in now["players"]}
        for first in before:    # oldest first: the run in which the fix was first given
            for fix in first["fixes"]:
                who = (now["instance"], fix["player"], fix["metric"])
                a = first["facts"].get(fix["metric"])
                if who in done or fix["player"] not in here or player not in (None, fix["player"]) or not a:
                    continue
                b = history._lookup(now, fix["metric"], first)
                if not b or a["num"] is None or b["num"] is None:
                    continue
                done.add(who)
                result = history._result(history._rate(first, a), history._rate(now, b), b["kind"], fix["goal"],
                                         history._minutes(now))
                out.append({"player": here[fix["player"]], "dungeon": now["dungeon"], "fix": fix["fix"], "label": b["label"],
                            "then": history._show(first, a), "now": history._show(now, b), "since": first["short_date"],
                            "result": result})
    return out


def table(archive, facts):
    """For the review: the last runs of this dungeon or raid side by side, this one last. None with fewer than three,
    because two are in 'Since last time' already."""
    before = [r for r in archive.runs(until=facts["ended"]) if r["instance"] == facts["instance"] and r["run_id"] != facts["run_id"]]
    runs = before[-(TABLE_RUNS - 1):] + [facts]
    if len(runs) < 3:
        return None
    rows = list(history.GROUP_ROWS)
    for p in facts["players"] if not facts.get("raid") else []:    # a raid has too many players for a row each
        rows.append((f"{p['key']}.overheal", f"{p['name']}, overhealing") if p["role"] == "healer" else
                    (f"{p['key']}.share", f"{p['name']}, share of damage"))
    cell = lambda r, id: r["facts"][id]["text"] if id in r["facts"] else ""
    return {"dates": [r["short_date"] for r in runs],
            "rows": [[label, *(cell(r, id) for r in runs)] for id, label in rows if id in facts["facts"]]}


def clean(text, most=160):
    """Text from a log or a review for a Discord message: no Markdown, links or mentions."""
    text = " ".join(re.sub(r"https?://\S+", "", str(text)).split())
    text = re.sub(r"[\\*_`~|<>\[\]@#]", "", text)
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _fix_lines(found):
    lines = []
    for title, results in (("Fixes that are working", ("Better",)), ("Fixes still open", ("Worse", "About the same", "Still to do"))):
        rows = [f for f in found if f["result"] in results]
        if rows:
            lines += ["", f"**{title}**"]
            lines += [f"- {clean(f['player'], 40)} in {clean(f['dungeon'], 40)}: {clean(f['fix'])} "
                      f"({clean(f['then'], 40)} on {f['since']}, {clean(f['now'], 40)} now)" for f in rows[:MOST_FIXES]]
            if len(rows) > MOST_FIXES:
                lines.append(f"- and {len(rows) - MOST_FIXES} more")
    return lines


def _fit(lines):
    while len("\n".join(lines)) > LIMIT:
        lines.pop()
    return "\n".join(lines)


def _day(at):
    local = datetime.fromtimestamp(at)
    return f"{local:%b} {local.day}"


def week_end(now):
    """The start of the Monday of the latest week that a digest is due for, or None in the first hours of a Monday."""
    local = datetime.fromtimestamp(now)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    if local < monday + timedelta(hours=POST_HOUR):
        monday -= timedelta(days=7)
    return monday.timestamp()


def week_before(end):
    return (datetime.fromtimestamp(end) - timedelta(days=7)).timestamp()    # not 7 x 24 hours when the clocks change


def digest(archive, end, commands=False):
    """The text about the week that ended at 'end', or "" if nobody played."""
    start = week_before(end)
    runs = archive.runs(start, end)
    if not runs:
        return ""
    earlier = archive.runs(start - LOOK_BACK * DAY, start)
    lines = [f"**The week in runs, {_day(start)} to {_day(end - DAY / 2)}**", _sentence(totals(runs))]
    last_week = [r for r in earlier if r["ended"] >= week_before(start)]
    if last_week:
        lines.append("The week before: " + _sentence(totals(last_week), hours=False))
    lines += _fix_lines(follow_ups(earlier, runs))
    if commands:
        lines += ["", "For more, use /stats."]
    return _fit(lines)


def _find(runs, who):
    """The key of the player that is meant, and the names of all of them."""
    names = {}
    for r in runs:
        for p in r["players"]:
            names[p["key"]] = p["name"]
    wanted = who.strip().lower()
    for test in (lambda k, n: wanted in (k, n.lower()), lambda k, n: n.lower().startswith(wanted)):
        found = [k for k, n in names.items() if test(k, n)]
        if len(found) == 1:
            return found[0], names
    return None, names


def stats(archive, now, who=""):
    """The answer to /stats: the group over the last weeks, or one player's latest runs."""
    since = now - RECENT * DAY
    runs = archive.runs(since)
    earlier = archive.runs(since - LOOK_BACK * DAY, since)
    if not runs and not earlier:
        return NO_RUNS
    if who.strip():
        key, names = _find(earlier + runs, who)
        if not key:
            known = ", ".join(sorted(clean(n, 40) for n in names.values())[:30])
            return f"I don't have runs for {clean(who, 40) or 'that name'}. I know: {known}."
        return _player(earlier, runs, key, names[key])
    if not runs:
        return f"Nobody has played in the last {RECENT} days. The latest run on record is from {earlier[-1]['date']}."
    lines = [f"**The last {RECENT} days**", _sentence(totals(runs))]
    rows = {}
    for r in runs:
        for p in r["players"]:
            row = rows.setdefault(p["key"], {"name": p["name"], "runs": 0, "deaths": 0, "shares": []})
            row["runs"] += 1
            row["deaths"] += _num(r, f"{p['key']}.deaths")
            if not r["raid"] and p["role"] != "healer" and f"{p['key']}.share" in r["facts"]:
                row["shares"].append(_num(r, f"{p['key']}.share"))
    table = [("Player", "Runs", "Deaths", "A run", "Damage in dungeons")]
    for row in sorted(rows.values(), key=lambda x: (-x["runs"], x["name"]))[:MOST_PLAYERS]:
        share = percent(sum(row["shares"]) / len(row["shares"])) if row["shares"] else ""
        table.append((clean(row["name"], 20), number(row["runs"]), number(row["deaths"]), f"{row['deaths'] / row['runs']:.1f}", share))
    widths = [max(len(r[i]) for r in table) for i in range(5)]
    lines += ["```", *("  ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths))).rstrip()
                       for r in table), "```"]
    if len(rows) > MOST_PLAYERS:
        lines.append(f"And {plural(len(rows) - MOST_PLAYERS, 'more player')} with fewer runs.")
    lines.append("Damage in dungeons is the average share of the group's damage, in dungeon runs only.")
    lines += _fix_lines(follow_ups(earlier, runs))
    lines += ["", "For one player's runs and fixes, add their name: /stats player"]
    return _fit(lines)


def _player(earlier, runs, key, name):
    mine = [r for r in earlier + runs if any(p["key"] == key for p in r["players"])]
    latest = mine[-PLAYER_RUNS:]
    lines = [f"**{clean(name, 40)}, the last {plural(len(latest), 'run')}**" if len(latest) > 1 else f"**{clean(name, 40)}, one run so far**"]
    for r in reversed(latest):
        me = next(p for p in r["players"] if p["key"] == key)
        parts = [f"{r['short_date']}, {clean(r['dungeon'], 40)}{' (raid)' if r['raid'] else ''}"]
        if me["role"] == "healer" and f"{key}.overheal" in r["facts"]:
            parts.append(f"{r['facts'][f'{key}.overheal']['text']} overhealing")
        elif f"{key}.share" in r["facts"]:
            parts.append(f"{r['facts'][f'{key}.share']['text']} of the damage")
        parts.append(plural(_num(r, f"{key}.deaths"), "death"))
        lines.append("- " + ", ".join(parts))
    fixes = _fix_lines(follow_ups([r for r in earlier + runs if r not in latest], latest, key))
    return _fit(lines + (fixes or ["", "No fixes to follow up yet. That takes two runs of the same dungeon or raid."]))
