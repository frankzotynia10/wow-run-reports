"""The app on a server, such as in a container: no icon and no windows.

Everything the tray app does goes on: the watcher, the bot, the digest. What it would show as a Windows notification is
posted in the Discord channel instead, because nobody looks at the screen of a server.
"""
import hashlib
import logging
import os
import signal
import threading
import time
from datetime import datetime

from . import __version__, client, config, discord, history, service, tray

log = logging.getLogger("wrr")
DAY = 86400
SAME_AGAIN = 6 * 3600        # the same notification is not posted again within this time
TOKEN_LASTS = 365 * DAY      # a token of "claude setup-token"; see code.claude.com/docs/en/authentication
TOKEN_WARN = 30 * DAY        # how long before the end the channel is told
TOKEN_AGAIN = 7 * DAY        # and how often after that
LOOK = 3600
STATUS_EVERY = 15            # seconds between notes for the tray app on the gaming PC, see client.py


class Notifier:
    """Stands in for the notifications of Windows."""

    def __init__(self, post=discord.post, now=time.time, load=config.load):
        self.post, self.now, self.load = post, now, load
        self.said = {}    # text -> when

    def __call__(self, text):
        log.info("notification: %s", text)
        if self.now() - self.said.get(text, -SAME_AGAIN) < SAME_AGAIN:
            return
        self.said = {t: at for t, at in self.said.items() if self.now() - at < SAME_AGAIN}
        try:
            url = self.load()["discord_webhook_url"]
            if url:
                self.post(url, text)
                self.said[text] = self.now()
        except (config.ConfigError, discord.DiscordError) as e:    # both are safe to print
            log.warning("the notification could not be posted in Discord: %s", e)


def token_note(folder, now, environ=None):
    """What to tell the channel about the Claude Code token of this server, or "".

    Claude Code does not say when such a token ends, so this counts from the day the app first saw it. A token that was made
    long before it was put here ends earlier than this says; then the review that fails says so in the channel.
    """
    token = (os.environ if environ is None else environ).get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    if not token:
        return ""
    file = os.path.join(folder, "server.json")
    mark = hashlib.sha256(token.encode()).hexdigest()[:16]    # to notice a new one; the token itself is never written down
    try:
        state = history.read_json(file)
        if state["token"] != mark:
            raise KeyError
        since, told = float(state["since"]), float(state["told"])
    except (OSError, ValueError, KeyError, TypeError):
        history.write_json(file, {"token": mark, "since": now, "told": 0})
        return ""
    end = since + TOKEN_LASTS
    if end - now > TOKEN_WARN or now - told < TOKEN_AGAIN:
        return ""
    history.write_json(file, {"token": mark, "since": since, "told": now})
    day = lambda at: f"{datetime.fromtimestamp(at):%B} {datetime.fromtimestamp(at).day}, {datetime.fromtimestamp(at).year}"
    when = f"stops working around {day(end)}" if end > now else f"was due to stop working around {day(end)}"
    return (f"Heads-up: the Claude Code token of the run review server was added on {day(since)}. These tokens last a year, so it "
            f"{when}. To renew it, run `claude setup-token` on any computer, put the new token in CLAUDE_CODE_OAUTH_TOKEN and "
            "restart the container.")


def run(lock, stop=None, notify=None, now=time.time, signals=True):
    """Runs until the process is told to end. Returns the exit code."""
    stop, notify = stop or threading.Event(), notify or Notifier()
    controller = tray.Controller(lock, notify)
    if signals:
        for name in ("SIGTERM", "SIGINT"):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    controller.thread.start()
    log.info("running as a server; notifications go to Discord")
    look = status = 0
    told = False
    try:
        while not stop.is_set() and controller.thread.is_alive():
            if now() >= status and controller.service:
                status = now() + STATUS_EVERY
                try:
                    client.write_status(controller.service.config["log_dir"], now(), controller.view(), __version__)
                except Exception as e:    # a folder that can't be written only costs the tray app its green light
                    if not told:
                        told = True
                        log.warning("the status for the tray app could not be written: %s", service.describe(e))
            if now() >= look:
                look = now() + LOOK
                try:
                    note = token_note(controller.dir, now())
                    if note:
                        notify(note)
                except Exception as e:
                    log.warning("the Claude Code token could not be looked at: %s", service.describe(e))
            stop.wait(1)
    finally:
        controller.close()
    return 0
