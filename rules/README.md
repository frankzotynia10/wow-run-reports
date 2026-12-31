# Rules files

Reviews and the Discord bot may only explain game mechanics that are written down here. Anything else they want to say
about how a spell works is worded as a question. The files are read again for every review and every question, so you
don't need to restart anything.

The files in this folder ship with the app. If you installed the app, don't edit them, because updates replace them. Put
your own rules in `%LOCALAPPDATA%\WoW run reports\rules` instead (right-click the tray icon and choose "Rules folder"):

- A rule with the same id replaces the one here for the same class or spec, even if your file has a different name.
- A rule with a new id is added. Its file needs one of the names below.
- If your version has a mistake in it, the one here is used.
- To stop a rule from being stated as a fact, copy it and set its status to `unconfirmed`.

Corrections that people suggest in Discord are saved in that folder too, once the bot's owner approves them. They have
`player` as their source.

If you run the app from source, this is the only folder.

## Which file is used

One file per spec, named `<class>-<spec>.md`. Capitals don't matter. `<class>.md` applies to every spec
of that class. If both exist, both are used.

| File | Used for |
| --- | --- |
| `druid-bear.md` | Bear tanks |
| `druid-cat.md` | Cat druids |
| `druid-balance.md` | Balance druids |
| `druid-restoration.md` | Restoration druids |
| `hunter.md` | Hunters of any spec |
| `mage.md` | Mages of any spec |
| `mage-fire.md`, `mage-frost.md`, `mage-arcane.md` | Fire, frost and arcane mages |
| `paladin-holy.md` | Holy paladins |
| `paladin-protection.md` | Paladin tanks |
| `paladin-retribution.md` | Retribution paladins |
| `priest.md` | Priests of any spec |
| `priest-holy.md`, `priest-shadow.md` | Holy and shadow priests |
| `rogue.md` | Rogues of any spec |
| `shaman.md` | Shamans of any spec |
| `shaman-restoration.md`, `shaman-enhancement.md`, `shaman-elemental.md` | Restoration, enhancement and elemental shamans |
| `warlock.md` | Warlocks of any spec |
| `warrior-fury.md` | Fury warriors |
| `warrior-arms.md` | Arms warriors |
| `warrior-protection.md` | Warrior tanks |

The files added on 2026-12-30 were written from guides and not yet checked against our own logs. Each says so at the top.

Specs the app can detect:

- druid: `bear`, `cat`, `balance`, `restoration`
- hunter: none, use `hunter.md`
- mage: `fire`, `frost`, `arcane`
- paladin: `holy`, `protection`, `retribution`
- priest: `holy`, `shadow`
- rogue: none, use `rogue.md`
- shaman: `restoration`, `enhancement`, `elemental`
- warlock: none, use `warlock.md`
- warrior: `fury`, `arms`, `protection`

`check-rules` reports rules in a file with any other name, because they're never used.

A player without a rules file still gets a full section. Any mechanics in it are worded as questions.

## Format

Each rule starts with `## ` and its id. After that come `name: value` lines, a blank
line and the rule in plain words. Everything before the first `## ` is a note to yourself and is ignored.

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
| `## id` | yes | Lower case letters, digits and hyphens. Must be unique across all files. Don't rename it later. |
| `status` | yes | `confirmed` or `unconfirmed`. Unconfirmed rules can only be used as questions. |
| `source` | yes | A link, `combat log` for something measured in our own logs, `tooltip` for something read in the game, or `player` for something one of us knows from playing. |
| `checked` | yes | The date you last checked it, `YYYY-MM-DD`. |
| `spells` | no | Spell names as the log writes them, separated by commas. |
| `value <name>` | no | A number the report may quote, with its unit. Lower case letters, digits and hyphens in the name. Repeat the line for more values. |
| text | yes | One or more lines after the blank line. |

Claude never types a number. It writes `{{rule.bear-swipe-targets.targets}}` and the app fills in
"3 enemies". A number that only appears in the text can't be quoted, so add a `value` line for any
number worth printing.

A rule with a mistake in it is skipped and the rest of the file still works. Check your edits with:

```
python wrr.py check-rules
```

In the installed app, run `& "$env:LOCALAPPDATA\Programs\WoW run reports\wrr.exe" check-rules`. It
checks both folders.