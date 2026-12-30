"""The short form of a run that goes to Claude with a question: is everything in it, under the ids that compact.GUIDE explains?"""
import re

from tests.test_bot import WithBot
from wow_run_reports import answers, compact, details, rules
from wow_run_reports.facts import slug
from wow_run_reports.validate import shown

NAMES = {"fenna": "Fenna", "brakka": "Brakka", "oswin": "Oswin"}


def number(text): return re.match(r"[\d.,]+%?", text)[0]


def read_events(text):
    """id -> number, from the deaths and pulls alone, the way GUIDE says to read them."""
    out, id = {}, ""
    for line in filter(None, text.split("\n")):
        head = re.match(r"((?:death|pull)\.\d+): (.*)", line)
        if head:
            id, rest = head.groups()
            if id.startswith("death"):
                m = re.fullmatch(r"(\w+), ([\d:]+ [AP]M)(?:, ([\d.]+) s into (pull\.\d+))?, taken ([\d,]+), healed ([\d,]+)", rest)
                out |= {f"{id}.time": m[2], f"{id}.taken": m[5], f"{id}.healed": m[6]} | ({f"{id}.into_pull": m[3]} if m[3] else {})
            else:
                m = re.fullmatch(r"(?:.+ \((?:Kill|Wipe)\), )?([\d:]+ [AP]M), (\d+) min, ([\d.]+) s, (.+?)(?:, deaths: (.+))?", rest)
                enemies = re.findall(r"(\d+) ([^,]+)", m[4])
                out |= {f"{id}.time": m[1], f"{id}.into_run": m[2], f"{id}.length": m[3], f"{id}.deaths": str(len((m[5] or "").split())),
                        f"{id}.enemies": str(sum(int(n) for n, _ in enemies))} | {f"{id}.enemy.{slug(name)}": n for n, name in enemies}
        elif line.startswith("from: "):
            for i, damage, hits in re.findall(r"(\d+)\. [^;]+ ([\d,]+) \((\d+)\)", line):
                out |= {f"{id}.from.{i}": damage, f"{id}.from.{i}.hits": hits}
        elif line.startswith("casts: "):
            for spell, times in re.findall(r"([^,@]+?)((?: @[\d.]+)+)", line.removeprefix("casts: ")):
                out |= {f"{id}.cast.{slug(spell)}.{i}": at for i, at in enumerate(re.findall(r"@([\d.]+)", times), 1)}
        elif line.startswith("enemy casts: "):
            out |= {f"{id}.enemy_casts.{slug(name)}": n for name, n in re.findall(r"([^,]+?) (\d+)(?:, |$)", line.removeprefix("enemy casts: "))}
        elif line.startswith("stop."):
            out[f"{id}.{line.split()[0]}"] = line.split()[1][1:]
        elif re.match(r"\d+\. ", line):
            i, before, rest = re.fullmatch(r"(\d+)\. ([\d.]+) (.+)", line).groups()
            out[f"{id}.{i}.before"] = before
            for name, m in (("health", re.search(r", ([\d.]+%)$", rest)), ("over", re.search(r"\(([\d,]+) over\)", rest)),
                            ("amount", re.search(r" ([\d,]+)(?: \([\d,]+ over\))?(?:, [\d.]+%)?$", rest))):
                if m:
                    out[f"{id}.{i}.{name}"] = m[1]
        elif re.match(r"\w+: ", line):
            who, did, casts = re.fullmatch(r"(\w+): (.*?); (.*)", line).groups()
            out |= {f"{id}.{kind}.{who}": n for kind, n in re.findall(r"(damage|healing|taken) (\d+)", did)}
            for one in casts.split(", ") if casts != "no casts" else ():
                spell, times, count = re.fullmatch(r"(.+?)((?: @\d+)+)?(?: (\d+))?", one).groups()
                at = re.findall(r"@(\d+)", times or "")
                out[f"{id}.casts.{who}.{slug(spell)}"] = count or str(max(1, len(at)))
                out |= {f"{id}.use.{who}.{slug(spell)}.{i}": x for i, x in enumerate(at, 1)}
    return out


class Compact(WithBot):
    def everything(self): return {**self.detail["facts"], **self.detail["more"]}

    def test_every_number_of_the_deaths_and_pulls_is_there(self):
        self.detail["deaths"][0]["events"] += [[9.04, "hit", "Cave Lurker", "Melee", 300, 0, 0.7], [8.5, "heal", "Oswin", "Holy Light", 120, 30, 0.8],
                                               [7.0, "cast", "", "Swipe", None, 0, None], [2.0, "cast", "", "Swipe", None, 0, None],
                                               [1.5, "debuff on", "Cave Lurker", "Slow", None, 0, None]]
        self.detail["pulls"][0]["enemy_casts"] = {"Fear": 3}
        values = details.values(self.detail)
        found = read_events(compact.events(self.detail))
        for id, value in found.items():
            real = values[id]["text"]
            if ".use." in id or ".stop." in id or id.endswith((".length", ".into_pull", ".before")) or ".cast." in id:
                self.assertLessEqual(abs(float(value) - float(number(real))), 0.5 if ".use." in id or ".stop." in id else 0.05, id)
            else:
                self.assertEqual(value.replace(",", ""), (real if id.endswith(".time") else number(real)).replace(",", ""), id)
        # The name of something, the window and the pull of a death are explained once, or stand there in another way.
        self.assertEqual({i for i in values if i not in found and not i.endswith((".name", ".window", ".pull"))}, set())

    def test_every_other_fact_is_there(self):
        text = compact.facts(self.everything(), self.detail)
        found = {}
        for line in text.split("\n"):
            head, _, rest = line.partition(": ")
            who, _, kind = head.partition(".")
            if (who in NAMES or who == "run") and (kind in compact.LISTS or kind in compact.SECOND):
                for name, first, second in re.findall(r"(\S.*?) ([\d.,]+%?|\?)(?: \(([^)]+)\))?(?:, |$)", rest):
                    found[f"{head}.{slug(name)}"] = first
                    if second:
                        found[f"{who}.{compact.LISTS[kind]}.{slug(name)}"] = second
        for id, f in self.everything().items():
            if f"boss.{id.split('.')[1]}" in id and id.split(".")[-1] in compact.ELSEWHERE:
                continue    # in its pull and its deaths
            who, _, what = id.partition(".")
            if id in found:
                self.assertEqual(found[id], f["text"].split(" ")[0], id)
            elif what.partition(".")[0] in compact.SECOND and what.count("."):
                self.assertIn(f["text"].split(" ")[0], compact.NOTHING, id)
            else:
                self.assertIn(f"{what if who in NAMES else id if who == 'run' else id.split('.')[-1]} {shown(f)}".split(".", 1)[-1], text, id)

    def test_nothing_about_a_player_is_lost(self):
        text = compact.facts(self.everything(), self.detail)
        for line in ("fenna.damage: Auto Shot 2,500 (74%), Pet Melee 900 (26%)", "run.enemy_casts: Frostbolt 4 (2)",
                     "brakka, Feral Charge: on_cast once, no_cast 0 times"):
            self.assertIn(line, text.split("\n"))

    def test_the_guide_is_true(self):
        """The ids in the examples have the shape of real ones."""
        self.assertEqual(slug("Hunter's Mark"), "hunters-mark")
        self.assertEqual(slug("Feral Charge (Bear)"), "feral-charge-bear")

    def test_a_rule_is_there_once_with_its_values(self):
        checker = answers.Checker(self.detail, rules.load()[0], "")
        text = compact.rules(checker)
        for r in checker.group_rules:
            self.assertEqual(text.count(r["text"]), 1)
            for name, value in r["values"].items():
                self.assertIn(f"{name} = {value}", text)
        self.assertIn("(unconfirmed)", text)
