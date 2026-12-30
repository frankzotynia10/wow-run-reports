"""What an answer in Discord may say besides what the log shows. See claims.py."""
from tests.test_bot import WithBot, say
from wow_run_reports import answers, rules


class Claims(WithBot):
    def errors(self, text, basis, cited=()): return answers.Checker(self.detail, rules.load()[0], "").check(say((text, basis, cited)))

    def rejected(self, basis, *texts, cited=()):
        for text in texts:
            with self.subTest(text):
                self.assertNotEqual(self.errors(text, basis, cited), [])

    def fine(self, basis, *texts, cited=()):
        for text in texts:
            with self.subTest(text):
                self.assertEqual(self.errors(text, basis, cited), [])

    def test_unknown_says_nothing_else(self):
        self.rejected("unknown", "The log doesn't show it, but Holy Light is stronger when Brakka wears plate.",
                      "The log doesn't show gear. Paladins should save bubble for wipes because it drops all threat.",
                      "The log doesn't show gear, plate boosts Holy Light.", "The log doesn't show it because Holy Light scales with spirit.",
                      "We can't tell from the log, so save cooldowns for the end.", "Brakka doesn't have enough armor.",
                      "The log doesn't show gear and it is best to wear plate.", "Holy Light doesn't have a cooldown.",
                      "The log doesn't show gear. Brakka died early.",
                      "The log doesn't show gear, undead are missing all armor.", "The log doesn't show gear, so here are the best spells: Holy Light.")

    def test_unknown_can_be_said_in_many_ways(self):
        self.fine("unknown", "The log doesn't show it.", "The log doesn't show why, because it has nothing on where people stood.", "That isn't in the log.", "We can't tell from the log. It only shows casts, damage and healing.",
                  "We can't tell from the log what Fenna should wear, because it doesn't show anyone's gear or talents.",
                  "The log doesn't show where anyone stood, so we can't tell if range was a problem.",
                  "The log doesn't show gear, talents or stats, only casts and damage.", "The log has no information about gear.",
                  "We can't tell from the log whether Holy Light scales with spirit.", "We can't tell from the log, so here are the pulls at each end.",
                  "The log doesn't show whether it was too late, because Brakka's rage at that moment is missing.", "What Oswin was thinking can't be seen in the log.",
                  "We can't tell the exact totals from the log, because healing is listed per pull and not per stretch of minutes.",
                  "We can't tell from the log whether Oswin was out of range, or whether line of sight was the problem.")

    def test_the_log_says_nothing_about_the_game_in_general(self):
        n = "Brakka took {{death.4.taken}} damage. "
        self.rejected("log", *(n + x for x in (
            "Demonic bosses enrage when low, so save cooldowns for the end.", "Bosses hit harder at low health.", "Undead are weak to fire.",
            "Save cooldowns for the end.", "Healers should always stay behind the tank.", "Whenever the boss is low, use everything.",
            "Plate is better than mail.")),
            "Brakka died after {{death.4.into_pull}} because demonic bosses enrage when low.",
            "There were {{run.wipes}}, so it is best to use potions early.")

    def test_the_log_can_tell_what_happened(self):
        self.fine("log", "Hits from several enemies wore Brakka down, for {{death.4.taken}} damage.", "The damage from the group of enemies outran the healing: Brakka took {{death.4.taken}} damage.",
                  "The main thing to try is getting heals onto Brakka sooner than {{boss.old-grumble.1.first_heal}}.", "Brakka died first, and the rest of us followed after {{boss.old-grumble.1.first_heal}}.",
                  "The longest pull was the {{pull.3.name}}, at {{pull.3.length}}. Nobody died in it, and it ended in a kill.",
                  "Oswin could start healing sooner, since the first heal came {{boss.old-grumble.1.first_heal}} into the pull.",
                  "Pull by pull, Oswin's healing was {{pull.1.healing.oswin}} and then {{pull.2.healing.oswin}}.",
                  "If so, probably yes, because Brakka took {{death.4.taken}} damage.",
                  "So the damage was spread over several pulls early on, {{pull.1.damage.fenna}} at first.")

    def test_a_rule_covers_what_it_is_about(self):
        self.fine("rule", "Swipe is a good choice when there are {{rule.bear-swipe.targets}}.", cited=["bear-swipe"])
        self.rejected("rule", "Swipe hits up to {{rule.bear-swipe.targets}}. Demonic bosses enrage when low.", cited=["bear-swipe"])

    def test_a_question_may_wonder(self):
        self.fine("question", "Does Holy Light scale with spirit?", "Does anyone know, from testing it with other gear, whether spirit helps Holy Light?",
                  "Which character is this about? If it was Brakka, what should the rule say?")
        self.rejected("question", "Undead are weak to fire. Did Brakka know?")

    def test_the_message_says_what_was_wrong(self):
        found = self.errors("Brakka took {{death.4.taken}} damage. Undead are weak to fire.", "log")
        self.assertIn("Undead are weak to fire", found[0])

    def test_an_attempt_says_which_boss(self):
        ratfoot = {"key": "ratfoot", "name": "Ratfoot", "wiped": False, "killed": True, "attempts": []}
        self.detail["bosses"].append(ratfoot)
        self.detail["facts"]["boss.ratfoot.1.name"] = dict(self.detail["facts"]["boss.old-grumble.1.name"])
        checker = answers.Checker(self.detail, rules.load()[0], "")
        a, b = "{{boss.old-grumble.1.name}}", "{{boss.ratfoot.1.name}}"
        for texts, posted in (
                ([f"Brakka used it in the {b}, but not in the {a}."],
                 "Brakka used it in the 1st attempt on Ratfoot, but not in the 1st attempt on Old Grumble."),
                ([f"Brakka died in the {a}.", "Oswin died in the {{boss.old-grumble.2.name}}."],
                 "Brakka died in the 1st attempt on Old Grumble. Oswin died in the 2nd attempt."),
                ([f"Old Grumble won. Brakka died in the {a}."], "Old Grumble won. Brakka died in the 1st attempt."),
                ([f"Brakka died in the {a} on Old Grumble."], "Brakka died in the 1st attempt on Old Grumble.")):
            with self.subTest(posted):
                self.assertEqual(checker.message(say(*((t, "log", ()) for t in texts))), posted)
