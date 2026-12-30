import copy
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

    def small(self, *players):
        """A log with enough lines to put the players in the group. Fighting runs from 0 to 40 seconds."""
        log = Log().enter(0)
        for i in range(41):
            log.swing(i, mob(), TANK, 5).cast(i, TANK, "Swipe", mob())
            for p in players:
                log.hit(i, p, mob(), "Stab", 5)
        return log

    def test_kicks_on_a_cast_and_not_on_a_cast(self):
        log = self.small()
        log.start(10, mob(4), "Bloodbolt").cast(11, TANK, "Pummel", mob(4)).cast(13, mob(4), "Bloodbolt", TANK, id=700)
        log.start(20, mob(4), "Frostbolt").cast(21, TANK, "Pummel", mob(4)).interrupt(21, TANK, mob(4), "Pummel", "Frostbolt")
        log.cast(30, TANK, "Pummel", mob(4))
        f = self.compute(log.leave(60))["facts"]
        self.assertEqual([f[f"brakka.pummel.{k}"]["num"] for k in ("on_cast", "no_cast", "cast_finished")], [2, 1, 1])
        self.assertEqual(f["brakka.pummel.cast_finished.spells"]["text"], "Bloodbolt (1)")

    def test_interrupted_channel(self):
        """A channel is logged as a finished cast, so only the interrupt shows that there was something to stop."""
        log = self.small().cast(20, mob(4), "Drain Life", TANK, id=700).cast(21, TANK, "Pummel", mob(4))
        f = self.compute(log.interrupt(21.1, TANK, mob(4), "Pummel", "Drain Life").leave(60))["facts"]
        self.assertEqual([f[f"brakka.pummel.{k}"]["num"] for k in ("on_cast", "no_cast")], [1, 0])
        self.assertEqual((f["run.enemy_casts"]["num"], f["run.enemy_casts_confirmed"]["num"], f["brakka.stops_confirmed"]["num"]),
                         (1, 1, 1))

    def test_group_and_player_count_the_same_stops(self):
        log = self.small()
        for t, school in ((10, "0x10"), (20, "0x1")):
            log.start(t, mob(4), "Conjure", school).aura(t + 1, "APPLIED", TANK, mob(4), "Bash", "DEBUFF").start(t + 5, mob(4), "Wait")
        f = self.compute(log.leave(60))["facts"]
        self.assertEqual((f["run.enemy_casts_inferred"]["num"], f["brakka.stops_inferred"]["num"]), (1, 1))

    def test_a_boss_effect_logged_as_cast_by_the_players_is_not_a_cooldown(self):
        log = self.small(HUNT).pull(20)
        for p in (TANK, HUNT):
            log.aura(25, "APPLIED", p, p, "Dreadful Gaze", "DEBUFF").cast(25, p, "Dreadful Gaze", p)
        log.cast(26, TANK, "Barkskin", TANK).aura(26, "APPLIED", TANK, TANK, "Barkskin").end(35, True, 15000).leave(60)
        d = self.compute(log)
        self.assertEqual(d["bosses"][0]["attempts"][0]["cooldowns"], "Barkskin")
        self.assertFalse([k for k in d["facts"] if "dreadful" in k])

    def test_an_ability_with_a_drawback_is_a_cast(self):
        """It puts a buff and a debuff with the same name on the player, and no target is logged."""
        log = self.small()
        for t in (20, 30):
            log.aura(t, "APPLIED", TANK, TANK, "Wild Swings", "DEBUFF").aura(t, "APPLIED", TANK, TANK, "Wild Swings").cast(t, TANK, "Wild Swings")
        self.assertEqual(self.compute(log.leave(60))["facts"]["brakka.casts.wild-swings"]["num"], 2)

    def test_healer_numbers(self):
        log = self.small(HUNT)
        for t, mana in ((10, 900), (11, 199), (12, 200), (13, 100)):
            log.cast(t, HEAL, "Holy Light", TANK, power=(0, mana, 1000, 50))
        log.heal(10, HEAL, TANK, "Holy Light", 300).heal(12, HEAL, HUNT, "Holy Light", 100).cast(14, HEAL, "Purify", TANK)
        for t in (14, 15):
            log.raw(t, f'SPELL_DISPEL,{HEAL[0]},"{HEAL[1]}",{HEAL[2]},0x0,{TANK[0]},"{TANK[1]}",{TANK[2]},0x0,1,"Purify",0x2,2,'
                       '"Venom",8,DEBUFF')
        f = self.compute(log.leave(60))["facts"]
        self.assertEqual((f["oswin.low_mana_casts"]["num"], f["oswin.dispels"]["num"], f["oswin.dispels.venom"]["num"]), (2, 2, 2))
        self.assertEqual((f["oswin.heal_to_tank"]["text"], f["oswin.lowest_mana"]["text"]), ("75%", "10%"))

    def test_buffs_from_before_the_dungeon(self):
        """No casts does not mean the buff was missing: its uptime is listed, and "0 casts" is not."""
        rules = lambda cls, spec: [{"spells": ["Aspect of the Hawk", "Aspect of the Cheetah", "Rapid Fire"]}] if cls == "hunter" else []
        log = self.small(HUNT).cast(1, HUNT, "Auto Shot", mob()).aura(20, "REMOVED", HUNT, HUNT, "Aspect of the Hawk").leave(60)
        f = self.compute(log, rules)["facts"]
        self.assertAlmostEqual(f["fenna.uptime.aspect-of-the-hawk"]["num"], 0.5, 2)
        self.assertEqual(f["fenna.uptime.aspect-of-the-cheetah"]["text"], "0%")
        self.assertEqual(f["fenna.casts.rapid-fire"]["num"], 0)
        self.assertNotIn("fenna.casts.aspect-of-the-hawk", f)

    def test_other_name_of_a_spell_is_not_a_zero(self):
        rules = lambda cls, spec: [{"spells": ["Feral Charge", "Feral Charge (Bear)", "Pummel"]}]
        log = self.small().cast(5, TANK, "Feral Charge (Bear)", mob()).cast(9, TANK, "Feral Charge (Bear)", mob())
        log.interrupt(9.2, TANK, mob(), "Feral Charge", "Drain Life").leave(60)
        f = self.compute(log, rules)["facts"]
        self.assertEqual((f["brakka.feral-charge.no_cast"]["num"], f["brakka.feral-charge.on_cast"]["num"]), (1, 1))
        self.assertNotIn("brakka.casts.feral-charge", f)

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

    def test_rules_about_enemy_and_pet_spells(self):
        rules = lambda cls, spec: [{"spells": ["Drench", "Snarl"]}]
        log = dungeon()
        log.lines.insert(-1, Log().cast(1900, PET, "Snarl", mob()).lines[0])
        log.lines.insert(-1, Log().start(1901, mob(), "Drench").lines[0])
        f = self.compute(log, rules)["facts"]
        self.assertFalse([k for k in f if k.endswith((".casts.drench", "fenna.casts.snarl"))])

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

    def verdict(self, metric, goal, last, now, kind="count", minutes=(60, 60), change=lambda new: None):
        """The result for one fix. None as a number leaves the fact out."""
        base = self.compute()
        base["facts"].pop(metric, None)
        base["more"].pop(metric, None)
        runs = []
        for n, m in zip((last, now), minutes):
            run = copy.deepcopy(base)
            run["facts"]["run.minutes"]["num"] = m
            if n is not None:
                run["facts"][metric] = {"text": f"{n}", "label": "x", "num": n, "kind": kind}
            runs.append(run)
        report = {"players": [{"player": "brakka", "change": [{"todo": "Do it", "metric": metric, "goal": goal}]}]}
        change(runs[1])
        fixes = history.compare(runs[1], history.record(runs[0], report, None))["fixes"]
        return fixes[0]["result"] if fixes else None

    def test_results_of_fixes(self):
        for goal, last, now, kind, result in (
                ("lower", 40, 10, "count", "Better"), ("lower", 11, 42, "count", "Worse"), ("higher", 10, 40, "count", "Better"),
                ("higher", 40, 10, "count", "Worse"), ("lower", 28, 24, "count", "About the same"),
                ("higher", 24, 28, "count", "About the same"), ("lower", 100, 74, "count", "Better"),
                ("higher", 0, 0, "count", "Still to do"), ("higher", 0, 1, "count", "Better"),
                ("higher", .44, .23, "share", "Worse"), ("higher", .70, .78, "share", "Better"),
                ("lower", .028, .033, "share", "About the same")):
            self.assertEqual(self.verdict("brakka.casts.thing", goal, last, now, kind), result, (goal, last, now))

    def test_counts_are_compared_by_the_hour(self):
        self.assertEqual(self.verdict("brakka.casts.thing", "lower", 20, 40, minutes=(60, 120)), "About the same")
        self.assertEqual(self.verdict("brakka.casts.thing", "lower", 20, 20, minutes=(120, 60)), "Worse")
        self.assertEqual(self.verdict("brakka.uptime.thing", "higher", .5, .5, "share", minutes=(60, 120)), "About the same")
        # The same single use in a shorter run is not an improvement, but the first one is.
        self.assertEqual(self.verdict("brakka.casts.thing", "higher", 1, 1, minutes=(131, 96)), "About the same")
        self.assertEqual(self.verdict("brakka.casts.thing", "higher", 0, 1, minutes=(131, 96)), "Better")

    def test_missing_facts(self):
        for metric, kind, goal, result in (
                ("brakka.immune.concussive-shot", "count", "lower", "Better"), ("brakka.pummel.cast_finished", "count", "lower", "Better"),
                ("brakka.pummel.on_cast", "count", "higher", "Worse"), ("brakka.uptime.battle-shout", "share", "higher", "Worse"),
                ("brakka.taken.cleave", "amount", "lower", "Better"), ("brakka.casts.thing", "count", "higher", "Worse"),
                # Left out for another reason than being zero.
                ("brakka.capped_swings", "share", "lower", None), ("brakka.low_mana_casts", "count", "lower", None),
                ("brakka.overheal.regrowth", "share", "lower", None), ("boss.old-grumble.3.first_heal", "seconds", "lower", None)):
            self.assertEqual(self.verdict(metric, goal, 7, None, kind), result, metric)

        def other_spec(run):
            next(p for p in run["players"] if p["key"] == "brakka")["spec"] = "cat"
        self.assertIsNone(self.verdict("brakka.casts.thing", "lower", 7, None, change=other_spec))

        def far_down_the_list(run):
            run["more"]["brakka.casts.thing"] = {"text": "9", "label": "x", "num": 9, "kind": "count"}
        self.assertEqual(self.verdict("brakka.casts.thing", "lower", 7, None, change=far_down_the_list), "About the same")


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
