"""The one facts file kept per dungeon or raid, and the comparison with it."""
import json
import os
import re

from .facts import number

# Runs differ this much by themselves, so smaller changes count as about the same.
SAME = 0.25           # counts and amounts an hour, and seconds: a quarter
SAME_SHARE = 0.05     # shares: five percentage points
# Facts that are left out when they are zero. Anything else that is missing is unknown.
ZERO = re.compile(r"[^.]+\.(?:(?:casts|pet_casts|immune|dispels|uptime|debuff_uptime|damage|damage_share|taken)\.[^.]+|"
                  r"[^.]+\.(?:on_cast|no_cast|cast_finished)|stops_confirmed|stops_inferred|dispels|parried)")
GROUP_ROWS = [("run.minutes", "Time inside"), ("run.bosses_killed", "Bosses killed"), ("run.wipes", "Wipes"),
              ("run.deaths", "Deaths"), ("run.enemy_casts_stopped_share", "Enemy spell casts stopped")]


def path(data_dir, instance): return os.path.join(data_dir, "history", f"{int(instance)}.json")


def write_json(file, data, indent=1):
    """Write to one side and swap in, so a crash never leaves half a file."""
    os.makedirs(os.path.dirname(file), exist_ok=True)
    tmp = file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, file)


def read_json(file):
    with open(file, encoding="utf-8") as f:
        return json.load(f)


def load(file, run_id=None):
    """The previous run, or None.

    The same run can be reviewed again: with the button, or when play went on after a review. The stored run is then
    this very run, so it is compared with the one stored inside it as "prior".
    """
    try:
        with open(file, encoding="utf-8") as f:
            stored = json.load(f)
        if stored["run_id"] == run_id:
            stored = stored.get("prior")
        return stored if stored and stored["facts"] and stored["players"] else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def record(facts, report, previous):
    """What to store after a report has been posted."""
    fixes = [{"player": p["player"], "fix": c["todo"], "metric": c["metric"], "goal": c["goal"]}
             for p in report["players"] for c in p["change"]]
    prior = {k: v for k, v in previous.items() if k != "prior"} if previous else None
    return {"run_id": facts["run_id"], "dungeon": facts["dungeon"], "date": facts["date"], "short_date": facts["short_date"],
            "players": [{k: p[k] for k in ("key", "name", "class", "spec")} for p in facts["players"]],
            "tank": facts["tank"], "healer": facts["healer"], "facts": facts["facts"], "more": facts["more"],
            "fixes": fixes, "prior": prior}


def _minutes(run): return max(run["facts"]["run.minutes"]["num"], 1)


def _lookup(run, id, before):
    """A fact of this run. A missing one is zero if the player is here with the same spec as before, else None."""
    f = run["facts"].get(id) or run["more"].get(id)
    spec = lambda r: next(((p["class"], p["spec"]) for p in r["players"] if p["key"] == id.split(".")[0]), None)
    if f or not ZERO.fullmatch(id) or not spec(run) or spec(run) != spec(before):
        return f
    old = before["facts"][id]
    return {**old, "num": 0, "text": "0%" if old["kind"] == "share" else "0"}


def _result(x, y, kind, goal, minutes):
    """x and y: last time and now, counts by the minute. minutes: how long this run was."""
    few = kind == "count" and abs(y - x) * minutes < 0.99    # less than one use more or less in a run of this length
    if few or abs(y - x) <= (SAME_SHARE if kind == "share" else SAME * max(abs(x), abs(y))):
        return "Still to do" if x == y == 0 and goal == "higher" else "About the same"
    return "Better" if (y < x) == (goal == "lower") else "Worse"


def _show(run, f):
    if f["kind"] in ("count", "amount"):
        rate = f["num"] / _minutes(run) * 60
        return f"{number(f['num'])} ({number(rate) if rate >= 10 else f'{rate:.1f}'.removesuffix('.0')}\u00a0an\u00a0hour)"
    return f["text"]


def _rate(run, f): return f["num"] / _minutes(run) if f["kind"] in ("count", "amount") else f["num"]


def compare(facts, previous):
    """Tables for the 'Since last time' section, plus prev.* facts the writer may quote."""
    if not previous:
        return None
    now, old = facts["facts"], previous["facts"]
    rows = [[label, old[id]["text"], now[id]["text"]] for id, label in GROUP_ROWS if id in old and id in now]
    for p in facts["players"] if not facts.get("raid") else []:    # a raid has too many players for a row each
        both = [(f"{p['key']}.share", f"{p['name']}, share of damage")]
        if p["role"] == "healer":
            both = [(f"{p['key']}.overheal", f"{p['name']}, overhealing")]
        elif p["role"] == "tank":
            both.append((f"{p['key']}.melee_share", f"Enemy swings aimed at {p['name']}"))
        rows += [[label, old[id]["text"], now[id]["text"]] for id, label in both if id in old and id in now]
    names = {p["key"]: p["name"] for p in previous["players"] + facts["players"]}
    here = {p["key"] for p in facts["players"]}
    fixes = []
    for fix in previous.get("fixes", []):
        a = old.get(fix["metric"])
        if fix["player"] not in here or not a:
            continue
        b = _lookup(facts, fix["metric"], previous)
        if not b or a["num"] is None or b["num"] is None:
            continue
        result = _result(_rate(previous, a), _rate(facts, b), b["kind"], fix["goal"], _minutes(facts))
        fixes.append({"player": names[fix["player"]], "fix": fix["fix"], "last": _show(previous, a), "now": _show(facts, b),
                      "label": b["label"], "result": result})
    return {"date": previous["short_date"], "rows": rows, "fixes": fixes, "facts": _prev_facts(facts, previous)}


def _prev_facts(facts, previous):
    """The biggest changes per player, as facts named prev.<id>."""
    out = {"prev.date": {"text": previous["short_date"], "label": "Date of the previous run", "num": None, "kind": "text"}}
    for id, _ in GROUP_ROWS:
        if id in previous["facts"]:
            out["prev." + id] = previous["facts"][id]
    for p in facts["players"]:
        changes = []
        for id, f in facts["facts"].items():
            old = previous["facts"].get(id)
            if id.startswith(p["key"] + ".") and old and f["num"] is not None and old["num"] is not None \
                    and f["kind"] in ("count", "share") and max(f["num"], old["num"]) >= (10 if f["kind"] == "count" else 0.05):
                x, y = _rate(previous, old), _rate(facts, f)
                changes.append((abs(y - x) / max(x, y, 1e-9), id, old))
        for _, id, old in sorted(changes, key=lambda c: -c[0])[:3 if facts.get("raid") else 10]:
            out["prev." + id] = old
    return {k: {**v, "label": "Last time: " + v["label"] if k != "prev.date" else v["label"]} for k, v in out.items()}
