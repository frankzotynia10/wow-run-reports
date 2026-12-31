# Running it on a server

The tray app runs on your gaming PC. If you'd rather keep that PC for games, the same program runs in a container on a
server: the watcher, the Discord bot and the weekly digest, without an icon. The gaming PC then only copies its combat
logs over.

What changes compared with the tray app:

- The bot is online all the time, not only while your gaming PC is on.
- The run history lives in PostgreSQL. Nothing is stored on the gaming PC.
- Notifications that Windows would show are posted in the Discord channel.
- There is no Settings window. Settings come from `.env`, or from `config/config.json` for the less common ones.

## 1. The server

You need Docker with the compose plugin.

```
git clone https://github.com/frankzotynia10/wow-run-reports
cd wow-run-reports
cp .env.example .env
```

Fill in `.env`:

| Name | What it is |
| --- | --- |
| `DISCORD_WEBHOOK_URL` | Where reviews are posted. In Discord: Edit Channel > Integrations > Webhooks. |
| `DISCORD_BOT_TOKEN` | Optional. See [The Discord bot](../README.md#the-discord-bot). |
| `CLAUDE_CODE_OAUTH_TOKEN` | Lets Claude Code write the reviews on your Claude subscription. See below. |
| `CLAUDE_API_KEY` | For the bot's answers, and a backup for reviews. From [platform.claude.com](https://platform.claude.com). |
| `POSTGRES_PASSWORD` | A password for the database that comes with the compose file. Letters and digits only. |
| `DATABASE_URL` | Only if you use a PostgreSQL server you already have. Then remove the `db` service from `compose.yaml`. |
| `LOGS_DIR` | The folder on the server that the gaming PC copies its logs to. The default is `./logs`. |
| `DELETE_LOGS_AFTER_DAYS` | Copied logs are deleted this many days after they were last written. The default is 7. |
| `TZ` | Your time zone, for the weekly digest on Monday at 9. |

Then make the folders and start it. The container runs as user 1000, which has to be able to write to both folders:

```
mkdir -p config logs
sudo chown 1000:1000 config logs
docker compose up -d --build
docker compose exec wow-run-reports wrr doctor
```

`doctor` checks Claude, the browser, the log folder, Discord and the database, and says what to fix.

### The Claude token

On any computer where Claude Code is signed in to your Pro or Max account, run:

```
claude setup-token
```

It prints a token that is good for one year. Put it in `.env` as `CLAUDE_CODE_OAUTH_TOKEN` and run
`docker compose up -d`.

How you find out that it needs renewing:

- A month before the year is over, and every week after that, the app posts a heads-up in the Discord channel. Claude
  Code doesn't say when a token ends, so the app counts from the day it first saw the token.
- If a review can't be written because the token stopped working, the app posts that in the channel after three tries
  and keeps the run. With `CLAUDE_API_KEY` set, the review is written with the key instead, and the channel is told
  that this happened and why.

Without a token, set `CLAUDE_API_KEY` and reviews are written with the key, billed per review.

## 2. The gaming PC

The tray app stays on the gaming PC. With a server in its settings it writes no reviews: it copies new combat logs to
the server with `scp` and shows how the server is doing. It changes and deletes nothing in the Logs folder.

1. Make an SSH key if you have none, and let the server accept it:

   ```
   ssh-keygen -t ed25519
   type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh user@server "cat >> ~/.ssh/authorized_keys"
   ```

   Use a key without a passphrase, or one that your ssh-agent holds, because the copy runs without you. Connect once
   by hand (`ssh user@server`) to accept the server's host key. The user on the server has to be able to write to the
   logs folder, and so does user 1000 of the container: the simplest is to make that user the owner and add your SSH
   user to its group, with the folder writable for the group.

2. Right-click the tray icon, open Settings and fill in "Server" with `user@server:/path/to/wow-run-reports/logs`.
   That is the `logs` folder next to `compose.yaml`. Save.

The badge on the tray icon is the state of the link:

| Badge | Meaning |
| --- | --- |
| Green check | Connected. The app on the server is running and has nothing to report. |
| Yellow exclamation mark | Something needs a look: the server reports a problem (a late review, a setting), the app on it has stopped, or a log could not be copied. The first line of the menu says which. |
| Red bar | No connection to the server. Logs wait on this PC and are copied when it is back. |

The app looks every 30 seconds. A log is copied once the game has left it alone for two minutes, which is what happens
when you leave a dungeon with an addon that turns logging off, or once the game is closed. So a run costs one copy and
its review arrives a few minutes later. "Copy logs now" in the menu doesn't wait. Logs older than three days are never
copied. Pause stops the copying. `wrr doctor` on the PC checks ssh and the link.

The server tells the tray app how it is doing through a small file, `wrr-status.json`, that it writes into the logs
folder every 15 seconds. The Discord webhook, tokens and database address are only on the server.

## What the server does with the logs

- A visit to a dungeon or raid without a boss pull gets no review, as always.
- A copied log is deleted `DELETE_LOGS_AFTER_DAYS` days after it was last written, once its runs are dealt with. The
  newest log always stays, because `/review` needs it.
- The original on your gaming PC is never touched.

## Updates by themselves

`scripts/deploy.sh` keeps the server on the latest release. It needs no git: it looks up the latest release, and only if
that is new it downloads it over the folder, builds the image and restarts. `.env`, `config/` and `logs/` stay. It also
starts the app again if it isn't running. The first time, it makes `.env` with a database password and stops until you
have filled in the rest.

Run it from whatever schedules things for you, once an hour is plenty:

```
/path/to/wow-run-reports/scripts/deploy.sh
```

The last line is `DEPLOYED v1.2.3`, `UNCHANGED v1.2.3`, `NEEDS_SETUP ...` or `FAILED ...`, and a line `CHANGED` before
it means that this is news since the last run.

To set a server up from nothing, without git:

```
mkdir -p /path/to/wow-run-reports && cd /path/to/wow-run-reports
curl -fsSL https://github.com/frankzotynia10/wow-run-reports/archive/refs/heads/main.tar.gz | tar -xz --strip-components=1
scripts/deploy.sh
```

## Day to day

| To | Run |
| --- | --- |
| See what it's doing | `docker compose logs -f wow-run-reports` |
| Check the setup | `docker compose exec wow-run-reports wrr doctor` |
| See the numbers | `docker compose exec wow-run-reports wrr stats` |
| Update | `scripts/deploy.sh`, or `git pull && docker compose up -d --build` |
| Change your own rules | Put files in `config/rules`. See [Your own rules](../README.md#your-own-rules). |

Other settings from the [table in the README](../README.md#settings) go in `config/config.json`, or in the environment
as `WRR_` plus the name in capitals, such as `WRR_OUTSIDE_MINUTES`. The environment wins.

On the gaming PC the tray app must have "Server" filled in. Without it, it writes reviews itself and every review
arrives twice.
