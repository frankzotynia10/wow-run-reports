# WoW run reports

Turns the combat log of a World of Warcraft: Forever dungeon or raid into a PDF review and posts it to Discord.
It's a small Windows app that sits in the system tray on your gaming PC. Ten minutes after your group is
out, it works out the numbers, has Claude write the text, makes the PDF and posts it. With the optional Discord bot,
your friends can ask questions about a run and correct the rules behind the advice.

- The app calculates every number. Claude only writes the words around them, and a draft with a number it typed itself
  is rejected.
- Game mechanics are only explained when they're in the files in `rules/`. Anything else is worded as a question.
- Your combat logs are only read, never changed or deleted.

Would you rather not run it on your gaming PC? It also runs in a container on a server, with the PC only copying its
logs over. See [Running it on a server](docs/server.md).

<img src="docs/tray-menu.png" alt="The tray menu of the app" width="245">

<p>
  <img src="docs/report-summary.png" alt="First page of a review, with the main numbers, the summary, who stood out and a damage chart of the group" width="49%">
  <img src="docs/report-player.png" alt="A player's page of a review, with a chart of the abilities, what is working and what to change" width="49%">
</p>

Made-up data.

## Install

You need 64-bit Windows 10 or 11, Microsoft Edge or Chrome, and [Claude Code](https://claude.com/claude-code)
signed in to your account.

1. In the game, turn on Options > Network > Advanced Combat Logging.
2. Install the [Chronicle Companion Forever](https://github.com/Emyrk/ChronicleCompanionForever) addon and let it log
   dungeons and raids. It starts and stops the combat log for you. Without an addon, type `/combatlog` when you enter; the log
   stops when you log out.
3. In Discord, open the channel's settings, go to Integrations > Webhooks, create a webhook and copy its URL.
4. Download `WoW-run-reports-setup-<version>.exe` from the
   [latest release](https://github.com/frankzotynia10/wow-run-reports/releases/latest) and run it. It asks for your log
   folder and webhook URL, checks that everything is ready and starts the app. You don't need admin rights.

The installer isn't signed, so Windows may say "Windows protected your PC". Click More info, then Run anyway. To check
the download first, compare `Get-FileHash <file>` with the `.sha256` file of the release.

Coming from the version that ran from a git clone? See [Moving from the git version](#moving-from-the-git-version).

## Daily use

There's nothing to do. The review shows up in Discord a few minutes after a run is over.

- A run is over after 10 minutes outside, or when the log has been silent for 30 minutes, for example after a crash.
  If you go back in sooner, it counts as the same run unless you reset the dungeon. If you take a longer break inside
  and then pull another boss, you get a new review of the whole run.
- Only runs with at least one boss pull are reviewed. Bosses out in the world are skipped.
- Raids get a layout of their own: the bosses and attempts first, then a table for the tanks, healers and damage, and a short
  note with one fix for each player ([sample with made-up data](docs/raid-sample.pdf)). A raid is any boss pull for a group of more than five.

## The tray icon

Windows 11 hides new icons at first. Drag it out of the `^` menu next to the clock. Click it to see what it's doing, or
right-click it for the menu.

| Icon | Meaning |
| --- | --- |
| Plain logo | Watching for finished runs |
| Three dots | Writing a review |
| Exclamation mark | Something's wrong. Hover over the icon to see what. |
| Two bars | Paused |
| Green check, yellow exclamation mark or red bar | Only with [a server](docs/server.md): connected, something needs a look, or no connection. |

| Menu item | What it does |
| --- | --- |
| Review latest run now | Reviews your latest run right away, even if it had no boss pull. |
| Last review | Shows whether the last one was posted, failed (the app keeps trying) or is queued. |
| Discord bot | Shows whether the bot is connected. Click it for details. |
| Settings | Opens the settings window. |
| Rules folder | Opens the folder for [your own rules](#your-own-rules). |
| Log | Opens the app's log. |
| Pause / Resume | While paused, the app doesn't write reviews or answer questions, even after a restart. Finished runs are saved and reviewed when you resume. |
| Check for updates | Looks for a new version. See [Updates](#updates). |
| Quit | Closes the app. If it was writing a review, it starts that one again next time. |

For a Stream Deck button, use the "Open" action with
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Review latest run.lnk`.

## The Discord bot

The bot is optional. It runs inside the app, so there's nothing to host, and it's only online while the app is running.
Once it's connected, it posts the reviews. If it can't, the webhook does.

### Set it up

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications), click New Application and give
   your bot a name.
2. Open the Bot page and turn on Message Content Intent. Save your changes.
3. On the same page, click Reset Token and copy the token. Keep it private: anyone who has it can control your bot.
4. Right-click the tray icon, open Settings and paste it in "Bot token".
5. Click "Invite bot", pick your server and approve. If the review channel is private, add the bot to it as well.
6. Add a Claude API key (see below) and click Save.

The bot connects within a minute. Settings and the tray menu show its status and tell you what to do if something's
missing.

### Add a Claude API key

Reviews are written with your Claude Code login. Everything people ask in Discord uses a Claude API key instead, and
never your login. Without a key, the bot still posts reviews, but it can't answer questions, take corrections or run
`/review`.

1. Sign in at [platform.claude.com](https://platform.claude.com), create an API key and paste it in Settings under
   "Claude API key (for the bot)".
2. Set a monthly spend limit there, so questions can't cost more than you want.

The API is billed separately. Max plans include monthly API credits, but you have to link them to your Console
organization before you can use them.

With Opus, expect about 20 cents for the first question about a run and 3 or 4 cents for follow-ups within five minutes.
Sonnet costs about half as much. Now and then an answer doesn't pass the checks and is written again, which costs a few
cents more. The log shows what each question cost.

The key is also a backup for reviews. If Claude Code isn't installed, is signed out or has hit its usage limit, the app
uses the key and shows a notification.

### Ask, correct and review

- **Ask about a run:** reply to a review, or mention the bot anywhere in the channel to ask about the latest run. Try
  "Why did we wipe on the last boss?" or "Who interrupted the most?" The answer goes in a thread under the review. In
  that thread, you don't need to mention the bot.
- **Correct a rule:** tell the bot what's wrong and how it really works, such as "Bash has a 45 second cooldown". It
  shows the current rule and the new one with Approve and Reject buttons. Only the bot's owner can use them: the person
  who created it in the Developer Portal, or the members of the team that owns it, except read-only ones. An approved rule
  is saved in your rules folder and applies from the next review.
- **Get a review:** `/review` reviews the latest run again.
- **See the numbers:** `/stats` shows the last 30 days: runs, bosses, wipes and deaths, a line for each player, and how the
  fixes from earlier reviews are going. `/stats player:<name>` shows one player's last 8 runs and their fixes. These
  numbers come from the [run history](#run-history), not from Claude, so `/stats` works without an API key and doesn't
  count toward the daily limit.

Answers follow the same rules as reviews. If the log doesn't show something, the bot says so. If its answer doesn't pass
the checks, it tells you it couldn't find a reliable answer instead of guessing.

### Limits

- The bot only reads the webhook's channel and the threads under its reviews. It ignores other bots.
- It answers 30 questions a day unless you change that in Settings. Corrections and `/review` count too. The count starts
  over at midnight. Set it to 0 to turn questions and `/review` off.
- It takes one question at a time, with up to 10 waiting. Reviews go first: if one is due while the bot is answering,
  the question waits and is answered afterward. If a run ends while a `/review` is being written, the new run is
  reviewed first and the `/review` starts over.
- Questions asked while the app was closed are answered when it's back, up to 24 hours later. If Discord doesn't take an
  answer, the bot keeps it and posts it once it can, also within 24 hours. `/review` only works while the bot is online.
- It knows the last 20 reviewed runs, starting with version 1.1.0.

## Run history

The app keeps the facts of every run it reviews. Runs are kept from the first review after you update to a version with
run history. The few runs an older version still had are taken over.

- **Weekly digest:** on Monday at 9 in the morning, or the next time the app runs after that, it posts a short message
  about last week: runs, bosses killed, wipes, deaths, the week before for comparison, and which fixes are working. A
  week without runs gets no message. Turn it off with `weekly_digest` in `config.json`.
- **Fixes over time:** a fix is followed from the first review that gave it to the latest run of the same dungeon or
  raid. Different dungeons aren't compared with each other.
- **In the review:** from the third run of a dungeon or raid, the review has a table with your last runs there side by
  side, up to five.
- **`/stats`** in Discord, or `wrr.exe stats` and `wrr.exe stats <name>` in a terminal.

### Where it's kept

Without a database in Settings, the history is `data/history.db`, a SQLite file on your PC.

To keep it in PostgreSQL instead, enter the address in Settings under "Database":

```
postgresql://user:password@host:5432/database
```

Add `?sslmode=require` for an encrypted connection, or `?sslmode=verify-full` to check the server's certificate as well.
The user needs the right to create tables in that database.

The history then lives only in that database, and no `history.db` is written. Reviews never wait for it: if the server
can't be reached when a review is posted, the run is put in `data/history-waiting` and sent once the server is back.
While it's away, `/stats` says so and the digest waits. Runs aren't moved from one place to the other when you change
the setting.

| Table | What's in it |
| --- | --- |
| `wow_runs` | One row per run: `run_id`, `instance`, `dungeon`, `raid` (0 or 1), `started` and `ended` (Unix time), `date`. |
| `wow_players` | Who was in a run: `key` (the name in lower case), `name`, `class`, `spec`, `role`. |
| `wow_facts` | Every number of a run: `id` such as `run.wipes` or `<player key>.deaths`, `num`, `kind`, `text` as shown in the review, `label`. Rows with `rest` = 1 are the ends of long lists. |
| `wow_fixes` | The fixes a review gave: `player`, `fix`, the `metric` it is measured by and the `goal` (higher or lower). |

The tables are the same in both, so a dashboard or your own tools can read either one.

## Your own rules

The app comes with the rules in `rules/`. To change one, open "Rules folder" in the tray menu and put your version in a
file there. A rule with the same id replaces the app's rule for the same class or spec, whatever the file is called. A
new id is added for the class or spec in the file name. All other rules still come from the app, so you keep getting
updates to them. You don't need to restart. The format is in [rules/README.md](rules/README.md).

Corrections you approve in Discord are saved in the same folder.

## Settings

Right-click the tray icon and choose Settings for the ones you're likely to change. All of them are in
`%LOCALAPPDATA%\WoW run reports\config.json`. If you edit that file, quit the app and start it again. Don't share it: it
holds your webhook URL, bot token, API key and the password of your database.

| Setting | In the window | Meaning |
| --- | --- | --- |
| `log_dir` | Combat log folder | The game's Logs folder. In the file, use `/` in the path, not `\`. |
| `discord_webhook_url` | Discord webhook URL | Where reviews are posted. It also tells the bot which channel to use. |
| `discord_bot_token` | Bot token | Turns on the Discord bot. |
| `bot_questions_per_day` | Bot questions per day | How many questions the bot takes in a day, from 0 to 1000. The default is 30. |
| `claude_api_key` | Claude API key (for the bot) | For questions, corrections and `/review`, and as a backup for reviews. |
| `claude_api_model` | Bot model | The Claude model used with the API key. The default is `claude-opus-5-6`. |
| `claude_model` | Review model | The Claude model for reviews. Leave it blank for Claude Code's default. |
| `outside_minutes` | | How long your group has to be outside before a run is over. The default is 10. |
| `stale_minutes` | | How long the log can be silent before a run is over. The default is 30. |
| `claude_path`, `browser_path` | | Only needed if the app can't find Claude Code or your browser. |
| `data_dir` | | Where the app keeps its data. Blank means the `data` folder next to `config.json`. |
| `weekly_digest` | | `true` or `false`: post the [weekly digest](#run-history). The default is `true`. |
| `server` | Server | If the reviews are made on [a server](docs/server.md): `user@server:/folder` for the combat logs. The app then only copies new logs there over ssh and shows how the server is doing: green for connected, yellow for a problem, red for no connection. The other settings are not used on this PC. |
| `delete_logs_after_days` | | Deletes combat logs this many days after they were last written. The default is 0: never. Meant for [a server](docs/server.md) that gets copies of your logs. Don't set it on your gaming PC unless you want the game's own logs deleted. |
| `database_url` | Database | A PostgreSQL database for the run history. Blank keeps it in a file on your PC. See [Where it's kept](#where-its-kept). |

You can also turn "Start when I sign in to Windows" on or off in the window. Windows stores that setting, so it isn't in the file.

## Updates

The app checks GitHub once a day and tells you when there's a new version. It never installs one on its own: right-click
the tray icon and choose "Update available". It downloads the installer, checks it against the SHA-256 of the release,
finishes the review it's working on and restarts. Your settings, history and rules stay the same.

If an update fails, the app goes back to the version you had and tells you. If it doesn't come back at all, for example
after a power outage during the update, download the installer and run it.

The SHA-256 catches a damaged download. It can't protect you if someone tampers with the release itself.

## Troubleshooting

Run this in a terminal. It checks Claude Code, the API key, the browser, the log folder, the webhook setting, the bot, the run
history and the rules:

```
& "$env:LOCALAPPDATA\Programs\WoW run reports\wrr.exe" doctor
```

Add `--test-post` to send a test message to Discord. The log is at `%LOCALAPPDATA%\WoW run reports\data\wrr.log`, or
choose Log in the tray menu.

If a review fails, the app tries again after 1, 5 and 15 minutes. If it still fails, it posts one comment in Discord with
the reason, saves the run and keeps trying less often. If it can't reach Discord, you get a Windows notification. A
`/review` that keeps failing is dropped after those tries, so just ask again later. With a bad API key, no
credit or an unknown model, it's dropped right away.

| What you see | What to do |
| --- | --- |
| Claude Code is not signed in | Run `claude auth login` in a terminal, then choose "Review latest run now". |
| Claude's usage limit has been reached | Wait for the limit to reset, or add an API key as a backup. |
| The text did not pass the checks | This usually fixes itself on a later try. The log has the reasons. |
| No review at all | Look for a new `WoWCombatLog` file in the Logs folder. If there isn't one, logging was off. |
| "Can't review ..." | The combat log was deleted before the review was finished, so the app dropped the run. |
| The combat log shows no group members | Turn on Advanced Combat Logging in the game. |
| The same review twice | Discord posted the first one, but the app never got the confirmation. If the bot is offline and can't check, the webhook posts the review within the hour, because twice is better than never. This is rare. |
| Discord bot: needs attention | Click that line in the tray menu. It tells you what to fix. |
| Discord bot: only posting reviews | Add a Claude API key in Settings. |
| The bot says the API account is out of credit | Check your credits and spend limit at platform.claude.com. |

## Privacy

What stays on your PC, in `%LOCALAPPDATA%\WoW run reports`:

- `data/history` has one file per dungeon or raid with the facts and fixes of the latest run and the one before it. That's what
  "since last time" compares with.
- `data/history.db` has the facts and fixes of every reviewed run, with character names, unless you set a database. See
  [Run history](#run-history).
- `data/runs` has the details of the last 20 reviewed runs, for questions: deaths, pulls, who cast what, the review text
  and the ids of the Discord messages. Each file is about 150 KB, and larger for a raid. It never contains lines copied from the combat log.
- `data/bot.json` has the ids of the messages the bot has handled, today's count, the last 50 rule changes people
  suggested and answers that still have to be posted.
- `data/state.json` is the queue, and `data/wrr.log` is the log. The log never contains your webhook URL, bot token,
  API key or database address.
- The PDF and its working files are deleted once the review is posted.

What's sent out:

- **To Anthropic, for a review:** the facts of the run, including character names, plus the rules and the comparison with
  last time.
- **To Anthropic, for a question:** the saved details of that run, the rules, the question, the Discord name of the person
  asking and the last few messages in the thread.
- **To Discord:** the review as a PDF, short comments when a review fails, and what the bot says: answers, suggested
  rule changes, replies to `/review` and `/stats`, and the weekly digest.
- **To your database, if you set one:** the facts and fixes of every run, with character names.
- **To GitHub:** only the daily update check. It says nothing about you or your PC.

Combat logs never leave your PC.

## Uninstall

Go to Windows Settings > Apps. You can choose to delete your settings, history and rules too. If you keep them, they're
used again the next time you install the app.

## Moving from the git version

Just run the installer. It finds the old version through its shortcut in the Startup folder, turns it off, and copies your
settings, queue, history and any rules you changed. Runs that were already reviewed aren't posted again. If a review is
being written, the installer waits for it, which can take up to an hour.

You don't need the old folder anymore, with one exception: if a Stream Deck button uses its `Review latest run.lnk`, keep
that file. It now opens the installed app. If the installer says it couldn't change the shortcut, delete it and point the
button at the [new one](#the-tray-icon), or you'll get every review twice. Don't run `install.ps1` in the old folder
again, because that turns the old version back on.

## Development

```
python3 -m unittest             # all tests, with made-up logs
python3 tests/acceptance.py     # compares real logs in ~/wow-logs with expected.json; skipped if they aren't there
python3 wrr.py run-now --no-post --log LOGFILE --out out/dec27 --previous out/dec26/record.json
```

The last one makes a review from one log without posting it. It uses the real Claude and a browser.
Never commit combat logs: they contain other players' names.

To run from source you need Python 3.11 or newer. It keeps `config.json` (start from `config.example.json`), `data` and
the rules in the clone, separate from the installed app, and it doesn't change what starts when you sign in. Don't let
both watch the same logs, or every review is posted twice.

```
python -m pip install -r requirements.txt    # for the icon, the bot and the API key
python wrr.py tray                           # the app
python wrr.py watch                          # reviews only, without the icon or the bot; needs no packages
```

The tests of the bot's connection and of the Claude API talk to small fake servers on your own computer. They're skipped if
the packages aren't installed.

`installer\build.ps1` builds the installer on Windows. For every pull request, GitHub Actions builds it, then installs,
uses, updates and removes it (`tests/installed.ps1`). To test updates, it also builds an older version that looks for
releases on the build server instead of GitHub (`tests/older.py`). The installer and a sample PDF are attached to each
run.

How "fixes from last time" are judged: counts are compared by the hour, and a change of less than a quarter counts as
about the same, because runs differ that much anyway. For percentages, such as how long a buff was up, the limit is five
percentage points.

### Making a release

1. Change `__version__` in `wow_run_reports/__init__.py` and merge that.
2. Tag it: `git tag v1.2.3 && git push origin v1.2.3`. The tag has to match the version.

GitHub Actions runs all tests, builds the installer and publishes it with its SHA-256. The app offers it within a day.
