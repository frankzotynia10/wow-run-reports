# WoW run reports

Turns the combat log of a World of Warcraft: Forever dungeon run into a PDF review and posts it to Discord.
A small app next to the clock runs on the gaming PC. Ten minutes after the group leaves the dungeon it works out
the numbers, has Claude Code write the text, prints the PDF with Microsoft Edge and posts it.

- Every number is calculated by this program. Claude only writes the words around them, and a report with a
  number it typed itself is rejected.
- Explanations of game mechanics come from the files in `rules/`. Anything else is worded as a question.
- Combat logs are only read, never changed or deleted.

<img src="docs/tray-menu.png" alt="The menu of the icon: review latest run now, last report, settings, rules folder, log, pause, check for updates and quit" width="245">

<p>
  <img src="docs/report-summary.png" alt="First page of a review, with the summary, a table of the players and the comparison with last time" width="49%">
  <img src="docs/report-player.png" alt="A player's page of a review, with what is working and what to change" width="49%">
</p>

A real run, with the player names changed.

## Install

You need 64-bit Windows 10 or 11, Microsoft Edge, and Claude Code signed in with your account.

1. Turn on the full combat log in the game: Options, Network, Advanced Combat Logging.
2. Install the [Chronicle Companion Forever](https://github.com/Emyrk/ChronicleCompanionForever) addon and let it log dungeons. It starts and stops the combat log for
   you. Without an addon, type `/combatlog` when you enter; the log stops when you log out.
3. In the Discord channel's settings, under Integrations, create a webhook and copy its address.
4. Download `WoW-run-reports-setup-<version>.exe` from the
   [latest release](https://github.com/frankzotynia10/wow-run-reports/releases/latest) and run it. It asks for the log
   folder and the webhook, checks Claude Code and Edge, and starts the app. It does not need admin rights.

The installer is not signed, so Windows SmartScreen may say "Windows protected your PC". Choose More info, then Run
anyway. To check the download first, compare `Get-FileHash <file>` with the `.sha256` file of the release.

### Coming from the git version

Run the installer. It finds the old watcher through its shortcut in the Startup folder, stops it, and takes over the
settings, the queue, the history and the rules you changed. Reviews that were already posted are not posted again. If a
review is being written, the installer waits for it, which can take up to an hour.

The old folder is no longer used. Only its `Review latest run.lnk` is changed: it now opens the installed app, so a
Stream Deck button that uses it keeps working as long as you keep that file. If the installer says that it could not
change the shortcut, delete it and point the button at the new one (see below), or you get reviews twice. Do not run
`install.ps1` in the old folder again: that brings the old watcher back.

## The icon

Windows 11 hides new icons at first: drag it out of the `^` menu next to the clock. Click it to see what it is doing,
right-click it for the menu.

| Icon | Meaning |
| --- | --- |
| The plain mark | Watching for finished runs |
| Three dots | Writing a report |
| Exclamation mark | A problem. Point at the icon to read what it is. |
| Two bars | Paused |

| Menu | What it does |
| --- | --- |
| Review latest run now | Makes a review right away, also of a run without a boss. |
| Last report | What happened to the latest one: posted, failed (it keeps trying) or queued. |
| Settings | Log folder, webhook, Claude model, and starting at sign-in. |
| Rules folder | Your own rules, see below. |
| Log | The program's own log. |
| Pause, Resume | While paused no new report is started, also after a restart. Finished runs are kept and reviewed when you resume. |
| Check for updates | See below. |
| Quit | Stops watching. A report that is being written is made after the next start. |

For a Stream Deck, use the "Open" action with
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Review latest run.lnk`.

## Updates

Once a day the app asks GitHub if there is a new release. It never installs one by itself: choose "Update available" in
the menu. It then downloads the installer, compares it with the SHA-256 of the release, waits for a report that is
being written, and restarts as the new version. Your settings, history and rules stay as they are.

If an update breaks off, the old version is put back, starts again and tells you. If the app does not come back at all, for
example because the power went off during the update, download the installer and run it.

The check sends nothing about you or your computer. The SHA-256 protects against a broken download, not against someone
who can change the release itself.

## Your own rules

The app comes with the rules in `rules/`. To change one, open "Rules folder" in the menu and put it in a file there. A
rule with the same id replaces the app's rule for the same players, whatever the file is called. A new id is added for
the class or spec that the file is named after. Everything else keeps coming from the app, so updated rules still reach
you. The format is in [rules/README.md](rules/README.md). No restart needed.

## Daily use

There is nothing to do. The review shows up in Discord a few minutes after a run is over.

- A run is over after 10 minutes outside, or when the log has been silent for 30 minutes after a crash inside.
  Going back in sooner continues the same run, unless the dungeon was reset. If you take a longer break inside and
  then pull another boss, a new review of the whole run follows.
- A run needs at least one boss pull. Raids are skipped.
- To remove the app: Windows Settings, Apps. It asks whether to delete your settings and history too. If you keep them, a
  later installation uses them again and only asks about starting at sign-in.

## Settings

Most are in the Settings window. All of them are in `%LOCALAPPDATA%\WoW run reports\config.json`. After editing that file,
quit the app and start it again. The file holds the webhook address, so do not share it: anyone who has the address can
post in the channel.

| Setting | Meaning |
| --- | --- |
| `log_dir` | The game's Logs folder. Use `/` in the path, not `\`. |
| `discord_webhook_url` | Where the reviews go. |
| `outside_minutes` | How long the group must be out before a run is over. |
| `stale_minutes` | How long a log may be silent, with nobody seen leaving, before a run is over. |
| `claude_path`, `browser_path` | Only needed if the program cannot find `claude.exe` or Edge. |
| `claude_model` | A model name for Claude Code. Empty uses its default. |
| `data_dir` | Where the queue and the last facts are kept. Empty means `data` next to `config.json`. |

## When something is wrong

Run this in a terminal. It checks the Claude sign-in, Edge, the log folder, the webhook and the rules:

```
& "$env:LOCALAPPDATA\Programs\WoW run reports\wrr.exe" doctor
```

Add `--test-post` to see a test message in Discord. The program's own log is `data\wrr.log`, also in the menu.

If a review fails, the watcher tries again after 1, 5 and 15 minutes. If it still fails it posts one comment in
Discord with the reason, keeps the run and goes on trying less often. If Discord itself cannot be reached you get
a Windows notification.

| What you see | What to do |
| --- | --- |
| Claude Code is not signed in | Run `claude auth login`, then choose "Review latest run now". |
| The text did not pass the checks | Usually fixes itself on a later try. The reasons are in the log. |
| No review at all | Look for a new `WoWCombatLog` file in the Logs folder. If there is none, logging was off. |
| "There will be no review of ..." | The combat log was deleted before the review was made. The run is dropped. |
| The combat log shows no group members | Advanced Combat Logging is off. |
| The same review twice | Discord took the first one but its answer got lost. This is rare. |

## What is kept

`data/history` holds one file per dungeon with the facts and fixes of the latest run, for "since last time". The
PDF, the page it is made from and the working files are deleted once the review is posted. The file also holds the run
before that one, without its own history: if the same run is reviewed again, that is what it is compared with.

"Fixes from last time" compares counts by the hour. A change of less than a quarter counts as about the same, because
runs differ that much by themselves. For shares, such as the time a buff was up, the limit is five percentage points.

## Working on it

```
python3 -m unittest             # all tests, with made-up logs
python3 tests/acceptance.py     # compares real logs in ~/wow-logs with expected.json; skipped if they are not there
python3 wrr.py run-now --no-post --log LOGFILE --out out/dec27 --previous out/dec26/record.json
```

The last one makes a report from one log without posting it. It uses the real Claude Code and a browser.
Never commit combat logs: they hold the names of other players.

Running from source needs Python 3.11 or newer. It keeps `config.json` (start from `config.example.json`), `data` and
the rules in the clone, apart from an installed app, and leaves starting at sign-in to that app. Do not let both watch
the same logs, or every review is posted twice.

```
python -m pip install -r requirements.txt    # only for the icon
python wrr.py tray                           # the app
python wrr.py watch                          # the same without an icon; needs no packages
```

`installer\build.ps1` builds the installer on Windows. GitHub Actions does that for every pull request, then installs,
uses, updates and removes it (`tests/installed.ps1`). For the updates it also builds an older version that looks for
releases on the build server instead of GitHub (`tests/older.py`). The installer and a sample PDF are attached to each run.

### Making a release

1. Change `__version__` in `wow_run_reports/__init__.py` and merge that.
2. Tag it: `git tag v1.2.3 && git push origin v1.2.3`. The tag has to match the version.

GitHub Actions runs all tests, builds the installer and publishes it with its SHA-256. The app offers it within a day.
