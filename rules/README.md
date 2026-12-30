# Rules files

The writer may only explain game mechanics that are written down here. Anything else it wants to say
about how a spell works comes out as a question. The files are read fresh for every report, so nothing
needs a restart.

These files ship with the app. In the installed app, do not edit them: an update replaces them. Put your
own rules in `%LOCALAPPDATA%\WoW run reports\rules` ("Rules folder" in the menu of the icon). A rule
there with the same id is used instead of the one here, for the same class or spec, also when it is in a
file with another name. A new id is added, and needs a file with one of the names below. If your version
has a mistake in it, the one here is used. To stop a rule from being stated as a fact, copy it and set
its status to `unconfirmed`. When running from source there is only this folder.

## Which file is used

One file per spec, named `<class>-<spec>.md`. Capitals do not matter. `<class>.md` applies to every spec
of that class. If both exist, both are used.

| File | Used for |
| --- | --- |
| `druid-bear.md` | Bear tanks |
| `paladin-holy.md` | Holy paladins |
| `hunter.md` | Hunters of any spec |
| `warrior-fury.md` | Fury warriors |

Spec names the program can detect:

- druid: `bear`, `cat`, `balance`, `restoration`
- hunter: none, use `hunter.md`
- mage: `fire`, `frost`, `arcane`
- paladin: `holy`, `protection`, `retribution`
- priest: `holy`, `shadow`
- rogue: none, use `rogue.md`
- shaman: `restoration`, `enhancement`, `elemental`
- warlock: none, use `warlock.md`
- warrior: `fury`, `arms`, `protection`

`check-rules` reports rules in a file with any other name, because they are never used.

Without a file, the player still gets a full section. Mechanics in it are worded as questions.

## Format

Each rule starts with `## ` and its id. Then come `name: value` lines, a blank line, and the rule in
plain words. Everything before the first `## ` is a note for you and is ignored.

```markdown
# Bear druid

Notes to self go here.

## bear-swipe-targets
status: confirmed
source: https://example.com/spell/swipe
checked: 2026-12-29
spells: Swipe
value targets: 3 enemies
value cost: 15 rage

Swipe hits up to 3 enemies in front of the bear and costs 15 rage.

## bear-roar-stacking
status: unconfirmed
source: https://example.com/spell/demoralizing-roar
checked: 2026-12-29
spells: Demoralizing Roar, Demoralizing Shout

Demoralizing Roar and Demoralizing Shout may not stack.
```

| Line | Needed | Meaning |
| --- | --- | --- |
| `## id` | yes | Lower case letters, digits and hyphens. Must be unique across all files. Do not rename it later. |
| `status` | yes | `confirmed` or `unconfirmed`. Unconfirmed rules can only be used as questions. |
| `source` | yes | An `http` or `https` address, `combat log` for something measured in our own logs, `tooltip` for something read in the game, or `player` for something one of us knows from playing. |
| `checked` | yes | The date you last checked it, `YYYY-MM-DD`. |
| `spells` | no | Spell names as the log writes them, separated by commas. |
| `value <name>` | no | A number the report may quote, with its unit. Lower case letters, digits and hyphens in the name. Repeat the line for more values. |
| text | yes | One or more lines after the blank line. |

The writer never types a number. It writes `{{rule.bear-swipe-targets.targets}}` and the program fills in
"3 enemies". A number that only appears in the text cannot be quoted, so add a `value` line for any
number worth printing.

A rule with a mistake in it is skipped and the rest of the file still works. Check your edits with:

```
python wrr.py check-rules
```

In the installed app: `& "$env:LOCALAPPDATA\Programs\WoW run reports\wrr.exe" check-rules`. It checks
both folders.