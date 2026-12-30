"""What the bot needs to answer questions about a run: the deaths, a timeline of the pulls and who cast what.

One small file per run in data/runs, written next to the report. It holds events that were picked out and counted, not log
lines. facts() gives every value in it an id, so an answer can quote it the way a report quotes its facts.
"""
import json
import logging
import os
import re
import threading
from collections import Counter, defaultdict, deque
from datetime import timedelta

from . import classes, facts, history
from .facts import DAMAGE, HEALS, clock, number, ordinal, percent, plural, slug

log = logging.getLogger("wrr")
BEFORE = 15.0         # seconds before a death that are kept
MOST_EVENTS = 60      # for one death
KEEP = 20             # runs
SHORT = 3.0           # seconds; what is left of a fight around a boss attempt and is shorter than this is not a pull
RUN_ID = re.compile(r"\d+-\d+")


class Analysis(facts.Analysis):
    """Counts what a report needs and also remembers the moments around each death."""

    def __init__(self, run):
        self.recent = defaultdict(deque)     # player -> the last seconds, as [ts, kind, from, what, amount, over, health]
        self.last_moments = {}               # (player, ts of the death) -> the same rows
        self.enemies = defaultdict(list)     # guid -> [name, first, last, first, last, ...]
        self.flow = []                       # (ts, player, "damage", "healing" or "taken", amount)
        self.first = None                    # (ts, clock on the wall) of the first line
        self.lost = False                    # something went wrong here; the report does not need this part
        super().__init__(run)

    def _event(self, ts, local, e):
        self.first = self.first or (ts, local)
        super()._event(ts, local, e)
        try:
            self._moment(ts, e)
        except (IndexError, ValueError, ZeroDivisionError):
            pass
        except Exception as error:
            if not self.lost:
                log.warning("details: %s", type(error).__name__)
            self.lost = True

    def _moment(self, ts, e):
        k = e[0]
        if len(e) < 9 or k == "COMBATANT_INFO" or k.startswith("ENCOUNTER"):
            return
        src, dst = self._member(e[1], e[3]), self._member(e[5], e[7])
        hurt = dst if dst and e[5] == dst.guid else None      # not a pet
        doer = src if src and e[1] == src.guid else None
        source = src.name if doer else e[2] if e[2] != "nil" else ""
        if k in DAMAGE:
            amount, over = int(e[DAMAGE[k]]), max(0, int(e[DAMAGE[k] + 2]))
            spell = "Melee" if k == "SWING_DAMAGE" else e[10]
            if hurt:
                health = self._health(e, 12, 14) if k != "SWING_DAMAGE" else None
                self._row(hurt, ts, "hit", source, spell, amount, over, health)
                self.flow.append((ts, hurt.key, "taken", amount))
            if src and self._enemy(e, 5, dst):
                self.flow.append((ts, src.key, "damage", amount))
            for i, member in ((1, src), (5, dst)):
                if self._enemy(e, i, member) and (dst if i == 1 else src):
                    self._seen(ts, e[i], e[i + 1])
        elif k == "SWING_DAMAGE_LANDED" and hurt:    # the same hit again, but with the health of who was hit
            row = self.recent[hurt][-1] if self.recent[hurt] else None
            if row and row[1] == "hit" and row[3] == "Melee" and ts - row[0] < 0.5:
                row[6] = self._health(e, 9, 11, hurt)
        elif k == "ENVIRONMENTAL_DAMAGE" and hurt:
            self._row(hurt, ts, "hit", "the surroundings", e[28], int(e[29]), 0, self._health(e, 9, 11))
            self.flow.append((ts, hurt.key, "taken", int(e[29])))
        elif k in HEALS:
            amount, over = int(e[31]), int(e[33])
            if hurt:
                self._row(hurt, ts, "heal", source, e[10], amount - over, over, self._health(e, 12, 14))
            if doer:
                self.flow.append((ts, doer.key, "healing", amount - over))
        elif k in ("SPELL_AURA_APPLIED", "SPELL_AURA_REMOVED") and hurt:
            harmful = e[12] == "DEBUFF" and not src
            if harmful or e[12] == "BUFF" and self._matters(e[10]):
                what = ("debuff" if harmful else "buff") + (" on" if k.endswith("APPLIED") else " off")
                self._row(hurt, ts, what, source, e[10])
        elif k == "SPELL_CAST_SUCCESS" and doer:
            self._row(doer, ts, "cast", doer.name, e[10])
        elif k == "UNIT_DIED" and hurt and hurt.deaths and hurt.deaths[-1][0] == ts:
            self.last_moments[hurt.key, ts] = [r for r in self.recent[hurt] if ts - r[0] <= BEFORE]
            self.recent[hurt].clear()

    @staticmethod
    def _matters(spell):
        return spell in classes.COOLDOWNS or any(w in spell.lower() for w in ("potion", "tonic", "shield", "protection"))

    @staticmethod
    def _enemy(e, i, member):
        return member is None and e[i].startswith(("Creature-", "Vehicle-")) and not int(e[i + 2], 16) & facts.FRIENDLY

    @staticmethod
    def _health(e, who, at, player=None):
        """The health the log shows with an event, if it is that of the one it happened to."""
        return round(int(e[at]) / int(e[at + 1]), 3) if e[who] == e[5] and int(e[at + 1]) else None

    def _seen(self, ts, guid, name):
        seen = self.enemies[guid] = self.enemies[guid] or [name]
        if len(seen) > 1 and ts - seen[-1] < facts.COMBAT_GAP:
            seen[-1] = ts
        else:
            seen += [ts, ts]

    def _row(self, player, ts, kind, source, what, amount=None, over=None, health=None):
        rows = self.recent[player]
        rows.append([ts, kind, source, what, amount, over, health])
        while rows and ts - rows[0][0] > BEFORE:
            rows.popleft()


# from the analysis to what is kept

def compute(run, a, data):
    """data: what facts.compute() returned for the same analysis. The text of the report is added later, see with_report()."""
    start = run.visits[0].t0
    local = lambda ts: clock(a.first[1] + timedelta(seconds=ts - a.first[0]))
    pulls = _pulls(a, start, local)
    deaths = []
    for ts, p, _ in a.deaths:
        rows = a.last_moments.get((p.key, ts), [])
        by = defaultdict(lambda: [0, 0])
        for r in rows:
            if r[1] == "hit":
                by[r[2], r[3]][0] += r[4]
                by[r[2], r[3]][1] += 1
        kept = rows
        if len(kept) > MOST_EVENTS:    # what they pressed matters less than what hit them
            spare = len(kept) - MOST_EVENTS
            kept = [r for i, r in enumerate(rows) if r[1] != "cast" or sum(x[1] == "cast" for x in rows[:i]) >= spare]
            kept = kept[-MOST_EVENTS:]
        deaths.append({
            "player": p.key, "time": local(ts), "at": round(ts - start, 1),
            "pull": next((i for i, x in enumerate(pulls, 1) if x["at"] - 1 <= ts - start <= x["at"] + x["length"] + 10), 0),
            "hits": sorted(([*names, *sums] for names, sums in by.items()), key=lambda h: -h[2]),
            "healed": sum(r[4] for r in rows if r[1] == "heal"), "cut": len(rows) - len(kept),
            "events": [[round(ts - r[0], 1), *r[1:]] for r in kept]})
    for i, pull in enumerate(pulls, 1):
        pull["deaths"] = sum(d["pull"] == i for d in deaths)
    keep = ("run_id", "instance", "dungeon", "date", "short_date", "started", "ended", "players", "bosses", "tank", "healer",
            "names", "facts", "more")
    names = set(data["names"]) | {r[i] for d in deaths for r in d["events"] for i in (2, 3) if r[i]}
    return {"version": 1, **{k: data[k] for k in keep}, "names": sorted(names),
            "report": None, "previous": None, "deaths": deaths, "pulls": pulls, "channel": 0, "messages": [], "threads": []}


def with_report(detail, report, comparison):
    return detail | {"report": report, "previous": comparison and {k: comparison[k] for k in ("date", "facts", "fixes")}}


def _cut(spans, holes):
    """What is left of the spans outside the holes."""
    for a, b in holes:
        spans = [part for x, y in spans for part in ((x, min(y, a)), (max(x, b), y)) if part[1] > part[0]]
    return spans


def _pulls(a, start, local):
    tries = Counter()
    spans = []
    for x in a.attempts:
        tries[x["name"]] += 1
        spans.append((x["t0"], x["t1"], x["name"], tries[x["name"]], {True: "Kill", False: "Wipe", None: "Not finished"}[x["won"]]))
    bosses = [(s[0], s[1] + 1) for s in spans]
    dead = [t for t, _, _ in a.deaths]
    spans += [(x, y, "", 0, "") for x, y in _cut([tuple(c) for c in a.combat], bosses)
              if y - x >= SHORT or any(x <= t <= y + 10 for t in dead)]
    pulls = []
    for t0, t1, boss, attempt, result in sorted(spans):
        inside = lambda t: t0 - 0.5 <= t <= t1 + 0.5
        enemies = Counter(e[0] for e in a.enemies.values() if any(x <= t1 and y >= t0 for x, y in zip(e[1::2], e[2::2])))
        casts, uses = {}, []
        for p in a.players:
            shown = set(a.cooldowns(p)) | classes.INTERRUPTS
            count = Counter({spell: sum(map(inside, times)) for spell, times in p.cast_times.items()})
            casts[p.key] = {spell: n for spell, n in count.most_common() if n}
            uses += [[round(t - t0, 1), p.key, spell] for spell, times in p.cast_times.items() if spell in shown
                     for t in times if inside(t)]
        flow = {}
        for t, who, kind, amount in a.flow:
            if inside(t):
                flow.setdefault(kind, Counter())[who] += amount
        enemy_casts = Counter(r[3] for r in a.enemy_starts if r[4] != facts.PHYSICAL and inside(r[0]))
        stops = [[round(t - t0, 1), who, spell, enemy, stopped, how] for t, who, spell, enemy, stopped, how in a.stopped if inside(t)]
        pulls.append({"at": round(t0 - start, 1), "time": local(t0), "length": round(t1 - t0, 1), "boss": boss, "attempt": attempt,
                      "result": result, "enemies": dict(enemies.most_common()), "casts": casts, "uses": sorted(uses),
                      "stops": sorted(stops), "enemy_casts": dict(enemy_casts), **{k: dict(v) for k, v in flow.items()}})
    return pulls


# ids for everything

def secs(x): return f"{x:.1f} second{'' if round(x, 1) == 1 else 's'}".replace(".0 ", " ")


def values(detail):
    """id -> fact, for everything that is not in the report's own facts. The prompt shows most of these as rows."""
    out = {}
    names = {p["key"]: p["name"] for p in detail["players"]}

    def put(id, text, label, num=None, kind="text"):
        out[id] = {"text": text, "label": label, "num": num, "kind": kind}

    for n, d in enumerate(detail["deaths"], 1):
        id, who = f"death.{n}", names.get(d["player"], d["player"])
        what = f"{ordinal(n)} death of the run, {who}"
        put(f"{id}.name", f"{ordinal(n)} death", f"{what}: how to refer to it")
        put(f"{id}.time", d["time"], f"{what}: clock time", None, "time")
        if d["pull"]:
            put(f"{id}.pull", _pull_name(d["pull"], detail["pulls"][d["pull"] - 1]), f"{what}: during this pull")
            put(f"{id}.into_pull", secs(max(0, d["at"] - detail["pulls"][d["pull"] - 1]["at"])), f"{what}: time since the pull began")
        window = f"in the last {BEFORE:.0f} seconds before it"
        put(f"{id}.window", f"{BEFORE:.0f} seconds", f"{what}: how far back the events go")
        total = sum(h[2] for h in d["hits"])
        put(f"{id}.taken", number(total), f"{what}: damage taken {window}", total, "amount")
        put(f"{id}.healed", number(d["healed"]), f"{what}: healing received {window}", d["healed"], "amount")
        for i, (source, spell, amount, hits) in enumerate(d["hits"], 1):
            put(f"{id}.from.{i}", number(amount), f"{what}: damage taken from {source or 'an unknown source'}, {spell}, {window}",
                amount, "amount")
            put(f"{id}.from.{i}.hits", plural(hits, "hit"), f"{what}: number of hits from {source or 'an unknown source'}, {spell}, {window}",
                hits, "count")
        for i, (before, kind, source, spell, amount, over, health) in enumerate(d["events"], 1):
            row = f"{what}: {kind}, {source}, {spell}"
            put(f"{id}.{i}.before", secs(before), f"{row}: time before the death", before, "seconds")
            if amount is not None:
                put(f"{id}.{i}.amount", number(amount), f"{row}: amount", amount, "amount")
            if over:
                put(f"{id}.{i}.over", number(over), f"{row}: overkill or overhealing", over, "amount")
            if health is not None:
                put(f"{id}.{i}.health", percent(health), f"{row}: {who}'s health in that log line", health, "share")

    for n, p in enumerate(detail["pulls"], 1):
        id, what = f"pull.{n}", _pull_name(n, p)
        put(f"{id}.name", what, f"{what}: how to refer to it")
        put(f"{id}.time", p["time"], f"{what}: start time", None, "time")
        put(f"{id}.into_run", plural(round(p["at"] / 60), "minute"), f"{what}: time since the run began")
        put(f"{id}.length", secs(p["length"]), f"{what}: length", p["length"], "seconds")
        put(f"{id}.enemies", plural(sum(p["enemies"].values()), "enemy", "enemies"), f"{what}: enemies", None, "count")
        put(f"{id}.deaths", plural(p["deaths"], "death"), f"{what}: player deaths", p["deaths"], "count")
        for name, count in p["enemies"].items():
            put(f"{id}.enemy.{slug(name)}", number(count), f"{what}: number of {name}", count, "count")
        for kind in ("damage", "healing", "taken"):
            for who, amount in p.get(kind, {}).items():
                put(f"{id}.{kind}.{who}", number(amount), f"{what}: {names.get(who, who)}, {kind}", amount, "amount")
        for who, casts in p["casts"].items():
            for spell, count in casts.items():
                put(f"{id}.casts.{who}.{slug(spell)}", plural(count, "cast"), f"{what}: {names.get(who, who)}, {spell}", count, "count")
        for spell, count in p["enemy_casts"].items():
            put(f"{id}.enemy_casts.{slug(spell)}", plural(count, "cast"), f"{what}: enemy {spell} casts started", count, "count")
        for i, (at, who, spell) in enumerate(p["uses"], 1):
            put(f"{id}.use.{i}", secs(max(0, at)), f"{what}: {names.get(who, who)} used {spell}, time since the pull began", at, "seconds")
        for i, (at, who, spell, enemy, stopped, how) in enumerate(p["stops"], 1):
            put(f"{id}.stop.{i}", secs(max(0, at)), f"{what}: {names.get(who, who)} stopped {stopped} with {spell} ({how})", at, "seconds")
    return out


def _pull_name(n, pull):
    return f"{ordinal(pull['attempt'])} attempt on {pull['boss']}" if pull["boss"] else f"{ordinal(n)} pull"


def rows(detail):
    """The deaths and pulls as short lines for the prompt. Every id in them is one of values()."""
    row = lambda *x: json.dumps(x[0] if len(x) == 1 else x, ensure_ascii=False, separators=(",", ":"))
    v = values(detail)
    text = lambda id: v[id]["text"] if id in v else ""
    out = []
    for n, d in enumerate(detail["deaths"], 1):
        id = f"death.{n}"
        out.append(f"\n{id}: " + row({"who": d["player"], **{k: text(f"{id}.{k}") for k in (
            "name", "time", "pull", "into_pull", "window", "taken", "healed")}}))
        out += [row(f"{id}.from.{i}", source, spell, text(f"{id}.from.{i}"), text(f"{id}.from.{i}.hits"))
                for i, (source, spell, _, _) in enumerate(d["hits"], 1)]
        if d["cut"]:
            out.append("(the oldest events and some casts are left out here)")
        out += [row(f"{id}.{i}", kind, source, spell, {k: text(f"{id}.{i}.{k}") for k in ("before", "amount", "over", "health")
                                                     if f"{id}.{i}.{k}" in v})
                for i, (_, kind, source, spell, *_) in enumerate(d["events"], 1)]
    for n, p in enumerate(detail["pulls"], 1):
        id = f"pull.{n}"
        first = {k: text(f"{id}.{k}") for k in ("name", "time", "into_run", "length", "enemies", "deaths")}
        if p["boss"]:
            first |= {"boss": p["boss"], "result": p["result"]}
        out.append(f"\n{id}: " + row(first))
        for kind in ("enemy", "damage", "healing", "taken", "enemy_casts"):
            found = {i[len(f"{id}.{kind}."):]: x["text"] for i, x in v.items() if i.startswith(f"{id}.{kind}.")}
            if found:
                out.append(f"{id}.{kind}: " + row(found))
        for who in p["casts"]:
            found = {slug(spell): text(f"{id}.casts.{who}.{slug(spell)}") for spell in p["casts"][who]}
            if found:
                out.append(f"{id}.casts.{who}: " + row(found))
        out += [row(f"{id}.use.{i}", who, spell, text(f"{id}.use.{i}")) for i, (_, who, spell) in enumerate(p["uses"], 1)]
        out += [row(f"{id}.stop.{i}", who, spell, enemy, stopped, how, text(f"{id}.stop.{i}"))
                for i, (_, who, spell, enemy, stopped, how) in enumerate(p["stops"], 1)]
    return "\n".join(out)


# the files

class Store:
    """data/runs. The watcher and the bot both write here, each from its own thread."""
    lock = threading.RLock()

    def __init__(self, data_dir):
        self.dir = os.path.join(data_dir, "runs")
        self.known = {}    # run id -> (time of the file, message ids, thread ids)

    def _file(self, run_id):
        if not RUN_ID.fullmatch(run_id):
            raise ValueError("not a run id")
        return os.path.join(self.dir, run_id + ".json")

    def load(self, run_id):
        """The details of a run, or None."""
        try:
            detail = history.read_json(self._file(run_id))
            return detail if detail["version"] == 1 and detail["run_id"] == run_id and detail["players"] else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, detail, message=None):
        """message: {"id", "channel"} of the report in Discord. The ids of earlier reviews of the same run stay known."""
        with self.lock:
            old = self.load(detail["run_id"]) or {"messages": [], "threads": [], "channel": 0}
            detail = detail | {k: old[k] for k in ("messages", "threads", "channel")}
            if message:
                detail["messages"] = [m for m in detail["messages"] if m != message["id"]] + [message["id"]]
                detail["channel"] = message["channel"]
            history.write_json(self._file(detail["run_id"]), detail, None)
            for run_id in self._newest()[KEEP:]:
                os.remove(self._file(run_id))

    def add_thread(self, run_id, thread):
        with self.lock:
            detail = self.load(run_id)
            if detail and thread not in detail["threads"] + detail["messages"]:
                detail["threads"].append(thread)
                history.write_json(self._file(run_id), detail, None)

    def _newest(self):
        """Run ids, the latest run first. The part after the hyphen is when it began."""
        found = [n[:-5] for n in (os.listdir(self.dir) if os.path.isdir(self.dir) else []) if n.endswith(".json")]
        return sorted((n for n in found if RUN_ID.fullmatch(n)), key=lambda n: -int(n.split("-")[1]))

    def runs(self):
        """{run id: (message ids, thread ids)}, the latest run first."""
        with self.lock:
            fresh = {}
            for run_id in self._newest():
                try:
                    stamp = os.stat(self._file(run_id)).st_mtime_ns
                except OSError:
                    continue
                known = self.known.get(run_id)
                if not known or known[0] != stamp:
                    detail = self.load(run_id)
                    known = detail and (stamp, detail["messages"], detail["threads"])
                if known:
                    fresh[run_id] = known
            self.known = fresh
            return {run_id: (messages, threads) for run_id, (_, messages, threads) in fresh.items()}
