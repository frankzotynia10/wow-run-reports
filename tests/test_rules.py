import os
import tempfile
import unittest

from wow_run_reports import rules

GOOD = """# Bear druid
A note that is ignored.

## bear-swipe
status: confirmed
source: https://example.com/swipe
checked: 2030-01-01
spells: Swipe, Maul
value targets: 3 enemies

Swipe hits up to 3 enemies
in front of the bear.

## bear-roar
status: unconfirmed
source: https://example.com/roar
checked: 2030-01-01

The roars may not stack.
"""


class Rules(unittest.TestCase):
    def test_good_file(self):
        found, problems = rules.parse(GOOD.replace("\n", "\r\n"))
        self.assertEqual(problems, [])
        self.assertEqual(found[0]["values"], {"targets": "3 enemies"})
        self.assertEqual(found[0]["spells"], ["Swipe", "Maul"])
        self.assertEqual(found[0]["text"], "Swipe hits up to 3 enemies in front of the bear.")
        self.assertEqual([r["status"] for r in found], ["confirmed", "unconfirmed"])

    def test_a_bad_rule_does_not_spoil_the_rest(self):
        for old, new, says in (("status: confirmed", "status: maybe", "status"), ("source: https://example.com/swipe\n", "", "source"),
                               ("checked: 2030-01-01", "checked: soon", "checked"), ("## bear-swipe", "## Bear Swipe", "id"),
                               ("value targets: 3 enemies\n", "value targets: 3 enemies", "blank line")):
            found, problems = rules.parse(GOOD.replace(old, new, 1))
            self.assertEqual([r["id"] for r in found], ["bear-roar"], says)
            self.assertIn(says, " ".join(problems))

    def test_sources(self):
        for source, ok in (("combat log", True), ("tooltip", True), ("player", True), ("a friend", False), ("ftp://example.com", False)):
            found, problems = rules.parse(GOOD.replace("https://example.com/swipe", source))
            self.assertEqual(len(found) == 2 and not problems, ok, source)

    def test_folder(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("druid-bear.md", "hunter.md", "README.md"):
                with open(os.path.join(d, name), "w") as f:
                    f.write(GOOD if name != "hunter.md" else GOOD.replace("bear-roar", "hunter-roar"))
            with open(os.path.join(d, "notes.md"), "w") as f:
                f.write(GOOD.split("## bear-roar")[0].replace("bear-swipe", "some-rule"))
            files, problems = rules.load(d)
        self.assertEqual(sorted(files), ["druid-bear", "hunter", "notes"])
        self.assertEqual(len(problems), 2)    # bear-swipe is in both files, and nobody is called notes
        self.assertIn("notes.md: some-rule: never used", problems[1])
        self.assertEqual(len(rules.for_spec(files, "druid", "bear")), 2)
        self.assertEqual([r["id"] for r in rules.for_spec(files, "hunter", "")], ["hunter-roar"])
        self.assertEqual(rules.for_spec(files, "", ""), [])

    def test_the_example_in_the_readme_is_valid(self):
        with open(os.path.join(rules.FOLDER, "README.md"), encoding="utf-8") as f:
            example = f.read().split("```markdown\n")[1].split("```")[0]
        found, problems = rules.parse(example)
        self.assertEqual((len(found), problems), (2, []))

    def test_the_real_rules_files_load(self):
        self.assertEqual(rules.load()[1], [])
