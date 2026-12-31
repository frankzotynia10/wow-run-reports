"""Posting to the Discord webhook. The address must never show up in a log line or an error. The bot is in link.py."""
import json
import os
import re
import time
import urllib.error
import urllib.request

from . import __version__

MAX_WAIT = 60    # longest rate limit to sit out here; longer ones go back to the queue
AGENT = f"DiscordBot (wow-run-reports, {__version__})"
API = "https://discord.com/api/v10"
SECRETS = re.compile(r"https?://\S*webhooks\S*|[\w-]{20,}\.[\w-]{4,}\.[\w-]{20,}|sk-ant-[\w-]+|postgres(?:ql)?://\S+",
                     re.I)    # webhooks, bot tokens, API keys, the database


def redact(text):
    return SECRETS.sub(lambda m: "[webhook]" if m.group(0).lower().startswith("http") else "[secret]", text)


class DiscordError(Exception):
    """Safe to print. unreachable means a comment in the channel would fail as well, rejected that trying again is no use."""

    def __init__(self, message, unreachable=False, retry_after=0, rejected=False):
        super().__init__(message)
        self.unreachable, self.retry_after, self.rejected = unreachable, retry_after, rejected


def _multipart(payload, file_path):
    boundary = "wrr" + os.urandom(12).hex()
    with open(file_path, "rb") as f:
        content = f.read()
    name = os.path.basename(file_path)
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; filename="{name}"\r\n'
            "Content-Type: application/pdf\r\n\r\n").encode()
    return head + content + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def _retry_after(error):
    try:
        return float(json.loads(error.read())["retry_after"])
    except (ValueError, KeyError, TypeError, OSError):
        try:
            return float(error.headers.get("Retry-After") or 5)
        except (ValueError, AttributeError):
            return 5.0


def _sent(body):
    """{"id", "channel"} of the new message, or None if the answer does not say."""
    try:
        found = json.loads(body)
        return {"id": int(found["id"]), "channel": int(found["channel_id"])}
    except (ValueError, KeyError, TypeError):
        return None


def post(url, text, file_path=None, opener=urllib.request.urlopen, sleep=time.sleep):
    """Returns {"id", "channel"} of the message, or None if Discord did not say."""
    if not url:
        raise DiscordError("no Discord webhook is set", unreachable=True)
    payload = {"content": text[:1900], "allowed_mentions": {"parse": []}}
    if file_path:
        body, kind = _multipart(payload, file_path)
    else:
        body, kind = json.dumps(payload).encode(), "application/json"
    waited = 0
    while True:
        failure = None
        try:
            request = urllib.request.Request(url + ("&" if "?" in url else "?") + "wait=true", data=body, method="POST",
                                             headers={"Content-Type": kind, "User-Agent": AGENT})
            with opener(request, timeout=60) as response:
                answer = response.read()
            return _sent(answer)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = max(0.0, _retry_after(e)) + 0.5
                if waited + wait <= MAX_WAIT:
                    waited += wait
                    sleep(wait)
                    continue
                failure = DiscordError("Discord is limiting requests", unreachable=True, retry_after=wait)
            elif e.code in (401, 403, 404):
                failure = DiscordError(f"Discord rejected the webhook (error {e.code})", unreachable=True)
            elif e.code >= 500:
                failure = DiscordError(f"Discord is having problems (error {e.code})", unreachable=True)
            else:
                failure = DiscordError(f"Discord refused the message (error {e.code})")
        except Exception as e:    # any of these can carry the address in its text
            failure = DiscordError(f"Discord could not be reached ({type(e).__name__})", unreachable=True)
        # Raised outside the except block so the original error is not attached to it.
        raise failure


def _ask(url, headers, opener):
    failure = None
    try:
        with opener(urllib.request.Request(url, headers={"User-Agent": AGENT, **headers}), timeout=15) as response:
            found = json.loads(response.read())
        if isinstance(found, dict):
            return found
        failure = DiscordError("Discord gave an unexpected answer")
    except urllib.error.HTTPError as e:
        failure = DiscordError(f"Discord said no (error {e.code})", rejected=e.code in (401, 403, 404))
    except Exception as e:    # any of these can carry the address in its text
        failure = DiscordError(f"Discord could not be reached ({type(e).__name__})", unreachable=True)
    raise failure


def lookup(url, opener=urllib.request.urlopen):
    """{"id", "channel_id", "guild_id"} of the webhook, as text. Needs no more than its address."""
    found = _ask(url, {}, opener)
    if not all(str(found.get(k) or "").isdigit() for k in ("id", "channel_id", "guild_id")):
        raise DiscordError("Discord gave an unexpected answer")
    return {k: str(found[k]) for k in ("id", "channel_id", "guild_id")}


def bot_app(token, opener=urllib.request.urlopen):
    """The application behind a bot token. For doctor."""
    return _ask(API + "/applications/@me", {"Authorization": "Bot " + token}, opener)
