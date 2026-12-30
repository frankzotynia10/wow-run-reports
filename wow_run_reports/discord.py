"""Posting to the Discord webhook. The address must never show up in a log line or an error."""
import json
import os
import time
import urllib.error
import urllib.request

from . import __version__

MAX_WAIT = 60    # longest rate limit to sit out here; longer ones go back to the queue


class DiscordError(Exception):
    """Safe to print. unreachable means a comment in the channel would fail as well."""

    def __init__(self, message, unreachable=False, retry_after=0):
        super().__init__(message)
        self.unreachable, self.retry_after = unreachable, retry_after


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


def post(url, text, file_path=None, opener=urllib.request.urlopen, sleep=time.sleep):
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
                                             headers={"Content-Type": kind, "User-Agent": f"DiscordBot (wow-run-reports, {__version__})"})
            with opener(request, timeout=60) as response:
                response.read()
            return
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = max(0.0, _retry_after(e)) + 0.5
                if waited + wait <= MAX_WAIT:
                    waited += wait
                    sleep(wait)
                    continue
                failure = DiscordError("Discord asked us to slow down", unreachable=True, retry_after=wait)
            elif e.code in (401, 403, 404):
                failure = DiscordError(f"Discord does not accept the webhook (error {e.code})", unreachable=True)
            elif e.code >= 500:
                failure = DiscordError(f"Discord has a problem (error {e.code})", unreachable=True)
            else:
                failure = DiscordError(f"Discord refused the message (error {e.code})")
        except Exception as e:    # any of these can carry the address in its text
            failure = DiscordError(f"Discord could not be reached ({type(e).__name__})", unreachable=True)
        # Raised outside the except block so the original error is not attached to it.
        raise failure
