import unittest

from wow_run_reports import classes, facts, history
from tests.fixture import HEAL, HUNT, PET, TANK, Log, dungeon, mob
from tests.test_logs import Folder


class Numbers(Folder):
    def compute(self, log=None, rules=None):
        (log or dungeon()).save(self.dir)
        return facts.compute(self.runs()[-1], rules)

    def test_whole_run(self):
        d = self.compute()
        f = {k: v["num"] for k, v in d["facts"].items()}
        self.assertEqual([(p["key"], p["role_label"]) for p in d["players"]],
                         [("fenna", "Hunter"), ("brakka", "Bear tank"), ("oswin", "Paladin healer")])
        self.assertAlmostEqual(f["run.minutes"], 1900 / 60, 1)
        self.assertEqual((f["run.bosses_killed"], f["run.boss_wipes"], f["run.trash_wipes"], f["run.deaths"]), (1, 1, 1, 6))
        # 30 swipes of 50 and one of 100; the repeated SWING_DAMAGE_LANDED lines do not count twice.
        self.assertEqual(f["brakka.damage"], 1600)
        self.assertEqual(f["fenna.damage"], 30 * 60 + 30 * 30 + 700)
        self.assertEqual(f["fenna.pet_damage"], 900)
        self.assertEqual(f["run.damage"], 1600 + 3400)
        self.assertAlmostEqual(f["fenna.boss_share"], 700 / 800)
        self.assertEqual(f["brakka.casts.swipe"], 30)
        self.assertEqual(f["oswin.healing"], 6 * 80 + 200 + 350)
        self.assertAlmostEqual(f["oswin.overheal"], 120 / 1150, 4)
        self.assertEqual(f["brakka.melee_faced"], 33)
        self.assertEqual(d["unreadable_lines"], 0)

    def test_stranger_is_not_in_the_group(self):
        d = self.compute()
        self.assertNotIn("Zorbo", str(d["players"]) + str(d["names"]))

    def test_interrupts(self):
        f = self.compute()["facts"]
        self.assertEqual(f["run.enemy_casts"]["num"], 4)
        self.assertEqual(f["run.enemy_casts_confirmed"]["num"], 1)
        self.assertEqual(f["run.enemy_casts_inferred"]["num"], 1)
        self.assertEqual(f["brakka.stops_inferred.with"]["text"], "Bash (1)")
        self.assertEqual(f["brakka.feral-charge.on_cast"]["num"], 1)

    def test_attempts(self):
        d = self.compute()
        boss, = d["bosses"]
        self.assertTrue(boss["wiped"] and boss["killed"])
        a, b = boss["attempts"]
        self.assertEqual((a["label"], a["result"], a["length"], a["taken"], a["healed"], a["first_heal"], a["cooldowns"]),
                         ("1st (8:16 PM)", "Wipe", "61 s", "300", "200", "20 s in", "None"))
        self.assertEqual((b["result"], b["cooldowns"]), ("Kill", "Frenzied Regeneration"))
        f = d["facts"]
        self.assertEqual(f["boss.old-grumble.1.death_order"]["text"], "Brakka, Oswin, Fenna")
        self.assertEqual(f["boss.old-grumble.1.healer_mana"]["text"], "90%")

    def test_rage_cap_and_uptime(self):
        log = Log().enter(0)
        log.aura(1, "REFRESH", HEAL, TANK, "Blessing of Kings").cast(1, HEAL, "Blessing of Kings", TANK)
        for i in range(60):
            log.swing(10 + i, TANK, mob(), 10, power=(1, 1000 if i < 15 else 300, 1000, 0)).cast(10 + i, TANK, "Maul", mob())
        for i in range(25):
            log.cast(20, HEAL, "Purify", TANK)
        log.aura(40, "REMOVED", HEAL, TANK, "Blessing of Kings").leave(100)
        f = self.compute(log)["facts"]
        self.assertEqual(f["brakka.capped_swings"]["text"], "25%")
        # Up when we came in, gone after 30 of the 59 seconds of fighting.
        self.assertAlmostEqual(f["brakka.uptime.blessing-of-kings"]["num"], 30 / 59, 2)

    def test_hostile_unit_owned_by_a_player_is_an_enemy(self):
        bubble = mob(20, "Trap Bubble")
        log = Log().enter(0)
        log.raw(1, f'SPELL_SUMMON,{TANK[0]},"{TANK[1]}",{TANK[2]},0x0,{bubble[0]},"{bubble[1]}",{bubble[2]},0x0,5,"Trap",0x1')
        for i in range(25):
            log.swing(2 + i, TANK, bubble, 10)
        self.assertEqual(self.compute(log.leave(60))["facts"]["brakka.damage"]["num"], 250)

    def test_feigned_death_is_not_a_death(self):
        log = Log().enter(0)
        for i in range(25):
            log.swing(i, HUNT, mob(), 5)
        log.cast(30, HUNT, "Feign Death").die(30.1, HUNT).die(50, HUNT, fake=1).leave(60)
        self.assertEqual(self.compute(log)["facts"]["run.deaths"]["num"], 0)

    def test_spell_from_the_rules_that_was_never_cast(self):
        rules = lambda cls, spec: [{"spells": ["Lay on Hands", "Pummel"]}] if cls == "paladin" else []
        f = self.compute(rules=rules)["facts"]
        self.assertEqual(f["oswin.casts.lay-on-hands"]["text"], "0 casts")
        self.assertNotIn("oswin.casts.pummel", f)

    def test_broken_events_do_not_stop_it(self):
        log = dungeon()
        log.lines.insert(5, "01/05/2030 20:00:02.000-5  SPELL_DAMAGE,Player-1-0000000A,\"Brakka-Testrealm-XX\",0x511,0x0,x")
        log.lines.insert(6, "01/05/2030 20:00:02.000-5  SWING_DAMAGE,Player-1-0000000A,\"Brakka-Testrealm-XX\",zzz,0x0,x,y,z,1")
        d = self.compute(log)
        self.assertEqual(d["facts"]["brakka.damage"]["num"], 1600)
        self.assertGreaterEqual(d["unreadable_lines"], 1)

    def test_empty_run(self):
        self.assertEqual(self.compute(Log().enter(0).leave(100))["players"], [])

    def test_history(self):
        old, new = self.compute(), self.compute()
        report = {"players": [{"player": "brakka", "change": [
            {"todo": "Swipe less", "metric": "brakka.casts.swipe", "goal": "lower"}]},
            {"player": "oswin", "change": [{"todo": "Save mana", "metric": "", "goal": "lower"}]}]}
        stored = history.record(old, report, None)
        new["facts"]["brakka.casts.swipe"] = {**new["facts"]["brakka.casts.swipe"], "num": 10, "text": "10 casts"}
        c = history.compare(new, stored)
        self.assertEqual([(f["player"], f["result"]) for f in c["fixes"]], [("Brakka", "Better")])
        del new["facts"]["brakka.casts.swipe"]    # not cast at all this time
        self.assertEqual(history.compare(new, stored)["fixes"][0]["now"], "0 (0\u00a0an\u00a0hour)")
        self.assertIn(["Wipes", "2 wipes", "2 wipes"], c["rows"])


class Specs(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(classes.detect({"Whirlwind": 9, "Heroic Strike": 50, "Pummel": 3}), ("warrior", "fury"))
        self.assertEqual(classes.detect({"Flash of Light": 90, "Purify": 5}, heals=True), ("paladin", "holy"))
        self.assertEqual(classes.detect({"Swipe": 90, "Healing Touch": 1}, tanks=True), ("druid", "bear"))
        self.assertEqual(classes.detect({"Auto Shot": 90}), ("hunter", ""))
        self.assertEqual(classes.detect({}), ("", ""))
        self.assertEqual(classes.role_label("", "", "damage"), "Damage")

    def test_ordinals(self):
        self.assertEqual([facts.ordinal(n) for n in (1, 2, 3, 4, 11, 22)], ["1st", "2nd", "3rd", "4th", "11th", "22nd"])
