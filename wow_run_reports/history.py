"""The one facts file kept per dungeon, and the comparison with it."""
import json
import os

from .facts import number

SAME = 0.10    # changes smaller than this count as about the same
GROUP_ROWS = [("run.minutes", "Time inside"), ("run.bosses_killed", "Bosses killed"), ("run.wipes", "Wipes"),
              ("run.deaths", "Deaths"), ("run.enemy_casts_stopped_share", "Enemy spell casts stopped")]


def path(data_dir, instance): return os.path.join(data_dir, "history", f"{int(instance)}.json")


def write_json(file, data):
    """Write to one side and swap in, so a crash never leaves half a file."""
    os.makedirs(os.path.dirname(file), exist_ok=True)
    tmp = file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, file)


def load(file, run_id=None):
    """The previous run, or None. If the stored run is this very run, use the one it was compared with."""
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
            "players": [{"key": p["key"], "name": p["name"]} for p in facts["players"]],
            "tank": facts["tank"], "healer": facts["healer"], "facts": facts["facts"], "fixes": fixes, "prior": prior}


def _minutes(run): return max(run["facts"]["run.minutes"]["num"], 1)


def _lookup(run, id):
    f = run["facts"].get(id)
    if f is None and (".casts." in id or ".pet_casts." in id) and any(p["key"] == id.split(".")[0] for p in run["players"]):
        return {"num": 0, "kind": "count", "text": "0 casts"}
    return f


def _show(run, f):
    if f["kind"] in ("count", "amount"):
        return f"{number(f['num'])} ({number(f['num'] / _minutes(run) * 60)}\u00a0an\u00a0hour)"
    return f["text"]


def _rate(run, f): return f["num"] / _minutes(run) if f["kind"] in ("count", "amount") else f["num"]


def compare(facts, previous):
    """Tables for the 'Since last time' section, plus prev.* facts the writer may quote."""
    if not previous:
        return None
    now, old = facts["facts"], previous["facts"]
    rows = [[label, old[id]["text"], now[id]["text"]] for id, label in GROUP_ROWS if id in old and id in now]
    for p in facts["players"]:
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
        a = _lookup(previous, fix["metric"]) if fix["metric"] else None
        if fix["player"] not in here or not a:
            continue
        b = _lookup(facts, fix["metric"])
        if not b or a["num"] is None or b["num"] is None:
            continue
        x, y = _rate(previous, a), _rate(facts, b)
        if abs(y - x) <= SAME * max(abs(x), abs(y)):
            result = "Still to do" if x == y == 0 and fix["goal"] == "higher" else "About the same"
        else:
            result = "Better" if (y < x) == (fix["goal"] == "lower") else "Still to do"
        fixes.append({"player": names[fix["player"]], "fix": fix["fix"], "last": _show(previous, a), "now": _show(facts, b),
                      "label": b.get("label") or a.get("label", ""), "result": result})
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
        for _, id, old in sorted(changes, key=lambda c: -c[0])[:10]:
            out["prev." + id] = old
    return {k: {**v, "label": "Last time: " + v["label"] if k != "prev.date" else v["label"]} for k, v in out.items()}
