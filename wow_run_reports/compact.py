"""Everything known about a run as short lines for the prompt of a question. Costs about a third of listing each fact.

What a fact is and its unit are said once, at the top, instead of behind each number, and a list has the name of each spell
with its number. The id of a fact follows from where it stands: under "anna", in the list "casts", "Aimed Shot 59" is
{{anna.casts.aimed-shot}}. GUIDE explains that to Claude. The checks don't depend on it: an id that does not exist is rejected.
The lines are the same for every question about a run, so the API can keep them in its cache.
"""
import re

from . import details
from .facts import slug
from .validate import shown

# Lists of a player or the run, one number for each spell or effect. The second of a pair is shown in brackets.
LISTS = {"damage": "damage_share", "casts": "", "pet_casts": "", "immune": "", "dispels": "", "heal_share": "", "overheal": "",
         "taken": "", "uptime": "", "debuff_uptime": "", "enemy_casts": "enemy_casts_stopped"}
NOTHING = ("0", "0%", "0.0%", "0.1%")    # not worth showing behind the first number
SECOND = {second: first for first, second in LISTS.items() if second}
KICKS = ("on_cast", "no_cast", "cast_finished", "cast_finished.spells", "no_cast_rage")    # <spell>.on_cast and so on
ELSEWHERE = ("name", "time", "length", "first_death", "first_death_at", "death_spread")    # of an attempt: its pull and deaths say it

GUIDE = """\
HOW TO READ THE DATA
- Everything has an id, and {{id}} prints it. The id follows from where it stands. A name in an id is in lower case, with
  hyphens for spaces and no apostrophes or brackets: "Hunter's Mark" is hunters-mark, "Feral Charge (Bear)" is
  feral-charge-bear. Units are left out in the lists below, but they are printed.
- "anna: share 52.3%" is {{anna.share}}. What such a word means is explained at the top of the facts.
- Lists of a player: "anna.casts: Aimed Shot 59" means {{anna.casts.aimed-shot}} prints "59 casts".
  - casts, pet_casts: "59 casts". A spell that is not there was not cast in the run.
  - damage: "Volley 60,190 (12%)" is {{anna.damage.volley}} and, for the part of all their damage, {{anna.damage_share.volley}}.
  - taken: damage taken from that enemy spell. The first is the biggest.
  - heal_share: part of their healing. overheal: how much of that spell's healing was overhealing.
  - uptime: share of fighting time the effect was on the player. debuff_uptime: that it was on at least one enemy.
  - dispels: how often that effect was removed. immune: that spell used on an enemy that is immune to it. Both print "3 times".
  - "anna, Pummel: on_cast 9 times" is {{anna.pummel.on_cast}}.
- run.enemy_casts: "Frostbolt 54 (6)" is {{run.enemy_casts.frostbolt}}, casts by enemies, and {{run.enemy_casts_stopped.frostbolt}},
  how many of those were stopped. Without brackets none were.
- "0" prints as "no", so 0 casts is "no casts", and 1 time prints as "once".
- A line that starts with prev. is about the run before this one.
- death.1 is the first death. {{death.1.name}} prints "1st death", so write "the" before it. It has time, pull, into_pull (time since the pull began), taken
  and healed (in the time before the death, {{death.1.window}}).
  - from: "2. Some Boss, Melee 565 (5)" is {{death.1.from.2}} damage in {{death.1.from.2.hits}}, which prints "5 hits".
  - After that come the events. "4. 12.5 heal Anna, Holy Light 734, 71%" is event 4: {{death.1.4.before}} prints "12.5 seconds", the
    time before the death, {{death.1.4.amount}} is the healing and {{death.1.4.health}} their health after it. Without a word like
    heal it is damage. "(94 over)" is {{death.1.4.over}}: overkill, or overhealing.
  - casts are by the player who died. "Swipe @13.2 @4.5" was cast twice: {{death.1.cast.swipe.1}} prints "13.2 seconds" and
    {{death.1.cast.swipe.2}} "4.5 seconds" before the death.
- pull.7 is the seventh pull, bosses included. {{pull.7.name}} prints "7th pull" or "2nd attempt on Some Boss", so
  write "the" before it. After it come time, into_run (minutes since the
  run began), length (in seconds) and the enemies: "2 Cave Bat" is {{pull.7.enemy.cave-bat}}, all of them together {{pull.7.enemies}}.
  {{pull.7.deaths}} is how many players died. If no deaths are listed, nobody did.
  - "anna: damage 5150, taken 745" is {{pull.7.damage.anna}} and {{pull.7.taken.anna}}. The third one is healing. One that is not there is 0,
    and has no placeholder.
  - After the semicolon is every spell that player cast in that pull, so what is missing was not cast. "Swipe 19" is
    {{pull.7.casts.anna.swipe}}, "19 casts". Without a number it was one cast. "Bash @5 @70" was cast twice, about 5 and 70 seconds after the pull
    began: {{pull.7.casts.anna.bash}} prints "2 casts", {{pull.7.use.anna.bash.1}} prints "4.8 seconds" and {{pull.7.use.anna.bash.2}}
    "70.1 seconds".
  - "enemy casts: Fear 3" is {{pull.7.enemy_casts.fear}}.
  - "stop.1 @29 anna, Bash: Cave Witch, Frostbolt (inferred)" means that Anna's Bash stopped a Frostbolt of the Cave Witch.
    {{pull.7.stop.1}} prints "28.8 seconds".
- The program did not work out totals over several pulls or deaths. Do not add things up yourself, and only say "most",
  "longest" or "biggest" when you compared all of them.
- Numbers in the review and in the messages are there to understand them. To print one, use the placeholder of the fact.

"""


def _name(item, label):
    """The spell or effect in a label that goes with this part of the id, as the log writes it."""
    words = label.split()
    return next((" ".join(words[i:j]).rstrip(":,") for i in range(len(words)) for j in range(i + 1, len(words) + 1)
                 if slug(" ".join(words[i:j])) == item), item)


def facts(found, detail, before=""):
    """found: id -> fact. before: "prev." if that is in front of every id."""
    people = {p["key"]: p["name"] for p in detail["players"]}
    bosses = {b["key"]: b["name"] for b in detail["bosses"]}
    singles, lists, kicks, means, rest = {}, {}, {}, {}, []
    for full, f in found.items():
        id = full.removeprefix(before)
        who, _, what = id.partition(".")
        kind, _, item = what.partition(".")
        label = f["label"].removeprefix("Last time: ")
        if who in people:
            label = label.removeprefix(people[who] + ": ").replace(people[who] + "'s", "their").replace(people[who], "them")
        if (who in people or who == "run") and item and (kind in LISTS or kind in SECOND):
            lists.setdefault((who, SECOND.get(kind, kind)), {}).setdefault(_name(item, label), {})[kind] = f["text"].split(" ")[0]
        elif who in people and item in KICKS:
            spell = _name(kind, label)
            kicks.setdefault((who, spell), []).append(f"{item} {shown(f)}")
            means.setdefault(f"SPELL.{item}", label.replace(spell, "SPELL"))
        elif who in people:
            singles.setdefault(who, []).append(f"{what} {shown(f)}")
            if label != what:
                means.setdefault(what, label)
        elif who == "boss" and what.partition(".")[0] in bosses:
            boss, _, last = what.partition(".")
            attempt, _, name = last.partition(".")
            if name in ELSEWHERE:
                continue
            singles.setdefault(f"boss.{boss}" + (f".{attempt}" if name else ""), []).append(f"{name or last} {shown(f)}")
            if label.partition(": ")[2] != (name or last):
                means.setdefault(name or last, label.partition(": ")[2])
        else:
            rest.append(f"{full} {shown(f)}" + (f": {label}" if not before else ""))
    out = ["What the words mean:"] + [f"{k}: {v}" for k, v in means.items()] if not before else []
    out += rest
    for who in dict.fromkeys(["run", *people, *singles]):
        if who in singles:
            out.append(f"{before}{who}: " + ", ".join(singles[who]))
        for (_, kind), items in ((k, v) for k, v in lists.items() if k[0] == who):
            if not any(kind in x for x in items.values()):    # only the second of the pair is known
                kind = LISTS[kind]
            second = LISTS.get(kind)
            out.append(f"{before}{who}.{kind}: " + ", ".join(
                f"{name} {x.get(kind, '?')}" + (f" ({x[second]})" if x.get(second, "0") not in NOTHING else "") for name, x in items.items()))
        out += [f"{before}{who}, {spell}: " + ", ".join(x) for (w, spell), x in kicks.items() if w == who]
    return "\n".join(out)


def events(detail):
    """The deaths and the pulls."""
    values = details.values(detail)
    text = lambda id: values[id]["text"]
    tenth = lambda x: f"{max(0, x):.1f}".removesuffix(".0")
    out = []
    for n, d in enumerate(detail["deaths"], 1):
        id = f"death.{n}"
        where = f", {tenth(d['at'] - detail['pulls'][d['pull'] - 1]['at'])} s into pull.{d['pull']}" if d["pull"] else ""
        out.append(f"\n{id}: {d['player']}, {d['time']}{where}, taken {text(id + '.taken')}, healed {text(id + '.healed')}")
        if d["hits"]:
            out.append("from: " + "; ".join(f"{i}. {source or 'unknown'}, {spell} {text(f'{id}.from.{i}')} ({hits})"
                                            for i, (source, spell, _, hits) in enumerate(d["hits"], 1)))
        if d["cut"]:
            out.append("(the oldest events and some casts are left out here)")
        casts = {}
        for before, kind, _, spell, *_ in d["events"]:
            if kind == "cast":
                casts.setdefault(spell, []).append("@" + tenth(before))
        out.append("casts: " + (", ".join(f"{spell} {' '.join(at)}" for spell, at in casts.items()) or "none"))
        for i, (before, kind, source, spell, amount, over, health) in enumerate(d["events"], 1):
            if kind in ("cast", "debuff off") or kind == "buff off" and before < 0.05:    # everything ends when someone dies
                continue
            line = f"{i}. {tenth(before)} " + ("" if kind == "hit" else kind + " ") + f"{source or 'unknown'}, {spell}"
            if amount is not None:
                line += " " + text(f"{id}.{i}.amount") + (f" ({text(f'{id}.{i}.over')} over)" if over else "")
            out.append(line + (f", {text(f'{id}.{i}.health')}" if health is not None else ""))
    out.append("")
    for n, p in enumerate(detail["pulls"], 1):
        id = f"pull.{n}"
        first = f"{id}: " + (f"{text(id + '.name')} ({p['result']}), " if p["boss"] else "")
        first += f"{p['time']}, {round(p['at'] / 60)} min, {tenth(p['length'])} s, " + \
            (", ".join(f"{count} {name}" for name, count in p["enemies"].items()) or "no enemies")
        died = [f"death.{i}" for i, d in enumerate(detail["deaths"], 1) if d["pull"] == n]
        out.append(first + (f", deaths: {' '.join(died)}" if died else ""))
        if p.get("brief"):
            out.append("(who did what in this pull was not kept)")
            continue
        if p["enemy_casts"]:
            out.append("enemy casts: " + ", ".join(f"{name} {count}" for name, count in p["enemy_casts"].items()))
        for player in detail["players"]:
            who = player["key"]
            did = ", ".join(f"{kind} {p[kind][who]}" for kind in details.FLOW if p.get(kind, {}).get(who))
            at = {}
            for t, w, spell in p["uses"]:
                if w == who:
                    at.setdefault(spell, []).append(f"@{max(0, t):.0f}")
            casts = ", ".join(spell + (" " + " ".join(at[spell]) if spell in at else f" {count}" if count > 1 else "") for spell, count in p["casts"].get(who, {}).items())
            if did or casts:
                out.append(f"{who}: {did or 'nothing'}; {casts or 'no casts'}")
        out += [f"stop.{i} @{max(0, t):.0f} {who}, {spell}: {enemy or 'unknown'}, {stopped} ({how})"
                for i, (t, who, spell, enemy, stopped, how) in enumerate(p["stops"], 1)]
    return "\n".join(out)


def rules(checker):
    """Each rule once, under the players it is for. Its spells are only listed if the text does not name them all."""
    out, groups = [], {}
    for r in checker.group_rules:
        groups.setdefault(tuple(p for p, rs in checker.rules.items() if r in rs), []).append(r)
    for who, found in groups.items():
        out.append(f"For {', '.join(who)}:")
        out += [f"{r['id']}{'' if r['status'] == 'confirmed' else ' (unconfirmed)'}: " +
                ("" if all(s in r["text"] for s in r["spells"]) else f"spells: {', '.join(r['spells'])}. ") +
                (f"values: {', '.join(f'{k} = {v}' for k, v in r['values'].items())}. " if r["values"] else "") + r["text"] for r in found]
    return "\n".join(out)


def review(report):
    """The words of the review, with the ids of the rules it used."""
    cited = lambda x: f" [{', '.join(x['rules'])}]" if x.get("rules") else ""
    out = [f"summary: {report['summary']}"] + [f"since last time: {report['since_last_time']}"] * bool(report.get("since_last_time"))
    for p in report["players"]:
        out.append(f"{p['player']}: {p['opening']}")
        out += [f"- works: {x['text']}{cited(x)}" for x in p["working"]]
        out += [f"- change: {x['title']}. {x['text']}{cited(x)}" for x in p["change"]]
    for b in report["bosses"]:
        out.append(f"{b['boss']}: {b['opening']} {b['after']}")
        out += [f"- plan: {x['text']}{cited(x)}" for x in b["plan"]]
    return "\n".join(re.sub(r"\s+", " ", line) for line in out)
