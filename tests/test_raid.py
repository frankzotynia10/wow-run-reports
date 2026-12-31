import copy
import os
import re

from wow_run_reports import answers, compact, details, facts, history, render, validate, writer
from tests.fixture import RAID_HEALERS, RAID_TANKS, RAIDERS, Log, dungeon, mob, raid, raid_report, RAID
from tests.test_logs import Folder

RULE = {"id": "swipe", "status": "confirmed", "spells": ["Swipe"], "values": {}, "text": "Swipe hits several enemies."}


class Raid(Folder):
    made = None    # the log is big, so it is only worked out once

    def setUp(self):
        super().setUp()
        if not Raid.made:
            path = raid().save(self.dir)
            run, = self.runs()
            analysis = details.Analysis(run)
            Raid.made = run, analysis, facts.compute(run, None, analysis)
            os.remove(path)
        self.run_, self.analysis, made = Raid.made
        self.facts = copy.deepcopy(made)
        self.text = lambda id: self.facts["facts"][id]["text"]

    def checked(self, change=lambda r: None):
        checker, report = validate.Checker(self.facts, {}), raid_report(self.facts)
        change(report)
        return checker.check(report), checker.filled(report)

    def html(self, comparison=None):
        return render.html(self.facts, self.checked()[1], comparison)

    def test_roles(self):
        roles = {p["name"]: p["role"] for p in self.facts["players"]}
        self.assertEqual(sorted(n for n, r in roles.items() if r == "tank"), sorted(RAID_TANKS))
        self.assertEqual(sorted(n for n, r in roles.items() if r == "healer"), sorted(RAID_HEALERS))
        self.assertEqual(len(roles), len(RAIDERS))
        self.assertEqual((self.text("run.tanks"), self.text("run.healers")), ("2 tanks", "4 healers"))
        self.assertAlmostEqual(sum(self.facts["facts"][f"{n.lower()}.healing_share"]["num"] for n in RAID_HEALERS), 1, 3)

    def test_bosses(self):
        kolm, twins, vael = self.facts["bosses"]
        self.assertEqual((kolm["killed"], kolm["wiped"], kolm["kill_length"], kolm["deaths"]), (True, False, "2 min 30 s", 1))
        self.assertEqual([(a["result"], a["length"], a["deaths"]) for a in twins["attempts"]],
                         [("Wipe", "1 min 35 s", "20"), ("Wipe", "2 min 50 s", "20"), ("Kill", "3 min 35 s", "3")])
        self.assertEqual(twins["attempts"][0]["killed_by"], "Cinder Wave (15), Doom Bolt (5)")
        self.assertEqual(twins["best"], "")
        self.assertEqual(vael["best"], self.text("boss.lord-vael.best"))
        self.assertEqual(vael["best"], vael["attempts"][1]["health"])
        self.assertEqual(self.text("boss.lord-vael.1.death_order"), "Elira, Sunna, Wendo, Pip, Rusk")

    def test_most_of_the_raid_dead_on_trash_is_a_wipe(self):
        self.assertEqual((self.text("run.boss_wipes"), self.text("run.trash_wipes")), ("4 wipes", "1 wipe"))

    def test_an_old_hit_is_not_what_killed_someone(self):
        log = Log().enter(0).pull(5, size=20)
        for i in range(10):
            log.swing(10 + i, mob(), RAID["Tharn"], 5)
        log.die(60, RAID["Tharn"]).end(70, False, 65000, size=20).leave(100).save(self.dir)
        f = facts.compute(self.runs()[0])["facts"]
        self.assertEqual(f["boss.old-grumble.1.deaths"]["num"], 1)
        self.assertNotIn("boss.old-grumble.1.killed_by", f)

    def test_report_checks(self):
        self.assertEqual(self.checked()[0], [])
        self.assertIn("working: needs 0 to 0", " ".join(self.checked(lambda r: r["players"][0].update(working=[{}]))[0]))
        self.assertIn("change: needs 1 to 1", " ".join(self.checked(lambda r: r["players"][0]["change"].append({}))[0]))
        self.assertIn("exactly one section for 'vex'", " ".join(
            self.checked(lambda r: r.update(players=[p for p in r["players"] if p["player"] != "vex"]))[0]))

    def test_prompt(self):
        rules = {p["key"]: [RULE] if p["key"] in ("vex", "nim") else [] for p in self.facts["players"]}
        prompt = writer.build_prompt(self.facts, rules, None)
        self.assertIn("This is a raid", prompt)
        self.assertNotIn("dungeon run", prompt)
        self.assertIn("Rules for nim, vex:", prompt)
        self.assertEqual(prompt.count("Swipe hits several enemies."), 1)

    def test_page(self):
        page = self.html()
        for text in ("Test Citadel raid review, Jan 5", "2 of 3", "The Ashen Twins", "Before the next raid", "Tharn’s combat log",
                     "inside the raid", "Best wipe at", "most healing", "most casts stopped"):
            self.assertIn(text, page)
        for name in RAIDERS:
            self.assertRegex(page, f"<h4 class=strip [^>]*>{name} ")
            self.assertIn(f"<b>{name}:</b>", page)
        self.assertNotIn("{{", page)
        self.assertNotIn("dungeon", page)

    def test_everything_is_escaped(self):
        nasty = lambda x: {k: v if k in ("player", "boss") else nasty(v) for k, v in x.items()} if isinstance(x, dict) else \
            [nasty(v) for v in x] if isinstance(x, list) else "<i>x</i>"
        report = nasty(self.checked()[1])
        self.facts["dungeon"] = self.facts["recorder"] = "<i>x</i>"
        for p in self.facts["players"]:
            p["name"] = p["role_label"] = "<i>x</i>"
        for b in self.facts["bosses"]:
            b["name"], b["attempts"] = "<i>x</i>", nasty(b["attempts"])
        fix = dict.fromkeys(("player", "fix", "label", "last", "now"), "<i>x</i>")
        page = render.html(self.facts, report, {"date": "<i>x</i>", "rows": [["<i>x</i>"] * 3], "facts": {},
                                                "fixes": [fix | {"result": "Better"}, fix | {"result": "About the same"}]})
        self.assertNotIn("<i>", page)

    def test_since_last_time(self):
        before = history.record(copy.deepcopy(self.facts), raid_report(self.facts), None)
        before["facts"]["vex.deaths"].update(num=20, text="20 deaths")
        c = history.compare(self.facts, before)
        self.assertEqual([r[0] for r in c["rows"]][:2], ["Time inside", "Bosses killed"])
        self.assertFalse([r for r in c["rows"] if "share" in r[0]])
        page = self.html(c)
        self.assertEqual(page.count("</svg>Better</td>"), 1)
        self.assertRegex(page, "About the same as last time: [^<]*Tharn")

    def test_details_for_the_bot(self):
        detail = details.compute(self.run_, self.analysis, self.facts)
        self.assertTrue(detail["raid"])
        for pull in detail["pulls"]:
            self.assertEqual(bool(pull["casts"]), bool(pull["boss"]))
        self.assertTrue(all(len(d["events"]) <= details.RAID_EVENTS for d in detail["deaths"]))
        self.assertIn("(who did what in this pull was not kept)", compact.events(detail))
        detail = details.with_report(detail, self.checked()[1], None)
        prompt = answers.build_prompt(detail, answers.Checker(detail, {}, "Why?"), "Why did we wipe?", "Ann")
        self.assertIn("Raid: Test Citadel", prompt)

    def test_a_dungeon_has_nothing_of_a_raid(self):
        dungeon().save(self.dir)
        d = facts.compute(self.runs()[0])
        self.assertNotIn("raid", d)
        self.assertFalse([k for k in d["facts"] if re.search(r"healing_share|killed_by|heal_to_tanks|run\.(tanks|healers|healing)$", k)])
