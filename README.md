# WoW run reports

Turns the combat log of a World of Warcraft: Forever dungeon run into a PDF review and posts it to Discord.
A hidden watcher runs on the gaming PC. Ten minutes after the group leaves the dungeon it works out the
numbers, has Claude Code write the text, prints the PDF with Microsoft Edge and posts it.

- Every number is calculated by this program. Claude only writes the words around them, and a report with a
  number it typed itself is rejected.
- Explanations of game mechanics come from the files in `rules/`. Anything else is worded as a question.
- Combat logs are only read, never changed or deleted.

## Setup on Windows

You need Python 3.11 or newer from python.org, Git, Microsoft Edge, and Claude Code signed in with your account.

1. Turn on the full combat log in the game: Options, Network, Advanced Combat Logging.
2. Install the [Chronicle Companion Forever](https://github.com/Emyrk/ChronicleCompanionForever) addon and let it log dungeons. It starts and stops the combat log for
   you. Without an addon, type `/combatlog` when you enter; the log stops when you log out.
3. In the Discord channel's settings, under Integrations, create a webhook and copy its address.
4. Clone this repository, open PowerShell in the folder and run:

   ```
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   It asks for the log folder and the webhook, writes `config.json`, adds a shortcut to the Startup folder and
   starts the watcher. It does not need admin rights.
5. To see a test message in Discord: `py wrr.py doctor --test-post`

`config.json` holds the webhook address. Git ignores it. Do not share it: anyone who has the address can post in the channel.

## Daily use

There is nothing to do. The review shows up in Discord a few minutes after a run is over.

- A run is over after 10 minutes outside, or when the log has been silent for 30 minutes after a crash inside.
  Going back in sooner continues the same run, unless the dungeon was reset. If you take a longer break inside and
  then pull another boss, a new review of the whole run follows.
- A run needs at least one boss pull. Raids are skipped.
- For a review right away, open `Review latest run.lnk` in this folder. For a Stream Deck, use the "Open" action
  with that shortcut. It also works for a run without a boss.
- To update: `git pull`. The watcher notices new code and restarts itself within a few minutes.
- To change the rules: edit the files in `rules/`, see [rules/README.md](rules/README.md). No restart needed.
- After changing `config.json`, run `install.ps1` again.
- To remove it: `powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall`

## Settings

| Setting | Meaning |
| --- | --- |
| `log_dir` | The game's Logs folder. Use `/` in the path, not `\`. |
| `discord_webhook_url` | Where the reviews go. |
| `outside_minutes` | How long the group must be out before a run is over. |
| `stale_minutes` | How long a log may be silent, with nobody seen leaving, before a run is over. |
| `claude_path`, `browser_path` | Only needed if the program cannot find `claude.exe` or Edge. |
| `claude_model` | A model name for Claude Code. Empty uses its default. |
| `data_dir` | Where the queue and the last facts are kept. Empty means `data` in this folder. |

## When something is wrong

Run `py wrr.py doctor`. It checks Python, the Claude sign-in, Edge, the log folder, the webhook and the rules.
The program's own log is `data/wrr.log`.

If a review fails, the watcher tries again after 1, 5 and 15 minutes. If it still fails it posts one comment in
Discord with the reason, keeps the run and goes on trying less often. If Discord itself cannot be reached you get
a Windows notification.

| What you see | What to do |
| --- | --- |
| Claude Code is not signed in | Run `claude auth login`, then open the shortcut to try again now. |
| The text did not pass the checks | Usually fixes itself on a later try. The reasons are in `data/wrr.log`. |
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

There are no packages to install.

```
python3 -m unittest             # all tests, with made-up logs
python3 tests/acceptance.py     # compares real logs in ~/wow-logs with expected.json; skipped if they are not there
python3 wrr.py run-now --no-post --log LOGFILE --out out/dec27 --previous out/dec26/record.json
```

The last one makes a report from one log without posting it. It uses the real Claude Code and a browser.
Never commit combat logs: they hold the names of other players.
