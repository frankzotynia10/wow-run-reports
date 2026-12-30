"""One question to the Claude API, with the official SDK and the user's own API key.

Only writer.Claude calls ask(). The library is only imported when there is a key, so everything else works without it.
Nothing of what is asked or answered, and nothing the library says about an error, goes into a log or an error text.
"""
import dataclasses
import json
import logging
import re
import threading
import time

from . import process

URL = "https://api.anthropic.com"
MODEL = "claude-opus-5-6"
SHORT = {"": MODEL, "default": MODEL, "opus": MODEL, "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5"}
# Dollars for a million tokens: input, output, cache read, cache write (5 minutes). From platform.claude.com, December 2026.
# The older ones are here because Anthropic can hand a request that the first model declines to one of them.
PRICES = {
    "claude-opus-5-6": (4, 20, .20, 5), "claude-opus-5-5": (4, 20, .20, 5),
    "claude-opus-5": (5, 25, .50, 6.25), "claude-opus-4-8": (5, 25, .50, 6.25),
    "claude-sonnet-5-6": (2, 10, .10, 2.5), "claude-sonnet-5-5": (2, 10, .10, 2.5), "claude-sonnet-5": (2, 10, .20, 2.5),
    "claude-haiku-5-5": (.10, .50, .01, .125),    # up to 100,000 tokens of input, which is more than we ever send
}
NEW = ("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6", "claude-sonnet-5-5")    # these take FALLBACKS
FALLBACKS = "server-side-fallback-2026-07-01"
EFFORT = "medium"
LONGEST = 64000          # tokens in an answer, the thinking included. Only a stop for when something is off.
RETRIES = 2              # by the SDK, for errors that can pass
LOOK = 0.5


class Trouble(Exception):
    """Safe to print. kind: "setup", "key", "credit", "limit", "down", "model", "request", "refused", "cut" or "schema"."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


# These follow "The review for X is delayed: " and "I can't answer right now: ".
SAYS = {
    "setup": "the anthropic package isn't installed",
    "key": "Claude didn't accept the API key",
    "credit": "the Claude API account is out of credit or has reached its spending limit",
    "limit": "the Claude API is limiting requests",
    "down": "the Claude API can't be reached",
    "model": "the bot's Claude model in Settings isn't available for this API key",
    "request": "the Claude API didn't accept the request",
    "refused": "Claude declined to write this",
    "cut": "Claude's answer was too long and got cut off",
    "schema": "Claude's answer came back in the wrong format",
}


def is_key(text):
    """Only real API keys. The token of a Claude Code login (sk-ant-oat...) looks a lot like one, but isn't meant for this."""
    return bool(re.fullmatch(r"sk-ant-api[\w-]{20,}", text, re.A))


def model(name):
    """The name the API knows. In Settings, people can use the short names of Claude Code."""
    name = re.sub(r"\[1m\]$", "", name.strip().lower())
    return SHORT.get(name, name)


@dataclasses.dataclass
class Usage:
    """What a report or a question cost, over all its tries."""
    calls: int = 0
    models: tuple = ()
    fresh: int = 0           # input tokens at the full price
    read: int = 0            # from the cache
    written: int = 0         # to the cache
    out: int = 0
    dollars: float = 0
    priced: bool = True      # False if a model isn't in the table

    def add(self, name, usage):
        counts = [getattr(usage, k, 0) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
        self.calls += 1
        if name not in self.models:
            self.models += (name,)
        self.fresh, self.out, self.read, self.written = (a + b for a, b in zip((self.fresh, self.out, self.read, self.written), counts))
        price = next((p for m, p in PRICES.items() if re.fullmatch(re.escape(m) + r"(-\d{8})?", name)), None)
        if price:
            self.dollars += sum(n * p for n, p in zip(counts, price)) / 1e6
        else:
            self.priced = False

    def __str__(self):
        cost = f"about ${self.dollars:.3f}" if self.priced else "unknown cost for this model"
        return f"{', '.join(self.models)}, {self.calls} {'call' if self.calls == 1 else 'calls'}, " \
               f"{self.fresh + self.read + self.written:,} tokens in ({self.read:,} from the cache), {self.out:,} out, {cost}"


def library():
    import anthropic
    quiet = logging.getLogger("anthropic")
    if not quiet.handlers:
        quiet.addHandler(logging.NullHandler())
        quiet.propagate = False
    return anthropic


def client(key, seconds=120):
    """seconds: how long it may be silent. While Claude thinks, a sign of life comes at least every 30 seconds."""
    anthropic = library()
    # The key and the address are always given, or variables and profiles made for other programs would be used.
    made = anthropic.Anthropic(api_key=key, base_url=URL, max_retries=RETRIES, open_telemetry=False,
                               timeout=anthropic.Timeout(seconds, connect=15))
    made._custom_headers = {}    # from ANTHROPIC_CUSTOM_HEADERS, which can hold another key
    return made


def self_check():
    """To see that the installed app has all of it. Returns the version of the library."""
    made = client("sk-ant-api-none")
    made.beta.messages, made.models    # imported on first use
    made.close()
    return library().__version__


NO_MONEY_429 = re.compile(r"credit balance|spend(?:ing)? (?:limit|cap)", re.I)    # others can be about too many requests
NO_MONEY = re.compile(NO_MONEY_429.pattern + r"|billing|usage limits?", re.I)


def _message(error):
    """What the API said. Only to look at, never to print."""
    body = error.body if isinstance(error.body, dict) else {}
    inner = body.get("error")
    return str((inner if isinstance(inner, dict) else body).get("message") or "")


def why(error):
    """Turns an exception of the library into Trouble. Goes by codes, because the texts can change.

    Only running out of money is also looked for in the text: that can come as a plain error 400.
    """
    anthropic = library()
    kind = "down"
    if isinstance(error, anthropic.APIStatusError):
        code, status, what = error.error_code or "", error.status_code, error.type or ""
        if status == 402 or what == "billing_error" or code.endswith("spend_limit_reached") or 400 <= status < 500 and \
                (NO_MONEY_429 if status == 429 else NO_MONEY).search(_message(error)):
            kind = "credit"
        elif status in (401, 403) or what in ("authentication_error", "permission_error"):
            kind = "key"
        elif status == 404 or what == "not_found_error":
            kind = "model"
        elif status == 429 or what == "rate_limit_error":
            kind = "limit"
        elif 400 <= status < 500 and status != 408 or what in ("invalid_request_error", "request_too_large"):
            kind = "request"
    return Trouble(kind, SAYS[kind])


def check_key(key, name):
    """Asks about the model, which is free. Raises Trouble."""
    try:
        anthropic = library()
    except ImportError:
        raise Trouble("setup", SAYS["setup"]) from None
    trouble = None
    try:
        with client(key, 20) as c:
            c.models.retrieve(model(name))
    except anthropic.AnthropicError as e:
        trouble = why(e)
    except Exception:
        trouble = Trouble("down", SAYS["down"])
    if trouble:
        raise trouble


def ask(parts, key, name, schema, system, seconds, usage, cancelled=lambda: False):
    """parts: (what stays the same between questions about a run, the rest). Returns the parsed answer, or None if it isn't JSON.

    Raises Trouble, or process.Interrupted when the program has to stop or cancelled() says so. The connection has a thread
    of its own: whatever it waits for, this returns within a second.
    """
    try:
        library()
    except ImportError:
        raise Trouble("setup", SAYS["setup"]) from None
    stop, done, box = threading.Event(), threading.Event(), {}

    def job():
        try:
            box["answer"] = _call(parts, key, model(name), schema, system, box, stop)
        except Trouble as e:
            box["trouble"] = e
        except Exception as e:    # the library can also pass on errors of the connection as they are
            try:
                box["trouble"] = why(e)
            except Exception:
                box["trouble"] = Trouble("down", SAYS["down"])
        finally:
            done.set()

    threading.Thread(target=job, name="claude api", daemon=True).start()
    end = time.monotonic() + seconds
    try:
        while not done.wait(LOOK):
            if process.interrupted() or cancelled():
                raise process.Interrupted
            if time.monotonic() > end:
                raise Trouble("down", "Claude took too long to answer")
    finally:
        stop.set()
        if "message" in box:    # also what was used up before it failed
            usage.add(box["message"].model, box["message"].usage)
    if "trouble" in box:
        raise box["trouble"]
    return box["answer"]


def _call(parts, key, name, schema, system, box, stop):
    anthropic = library()
    same, rest = parts
    content = [{"type": "text", "text": same, "cache_control": {"type": "ephemeral"}}]
    if rest:
        content.append({"type": "text", "text": rest})
    output, more = {"format": {"type": "json_schema", "schema": schema}}, {}
    if name in PRICES:    # an older model may not know these
        output["effort"] = EFFORT
        if name in NEW:
            more = {"betas": [FALLBACKS], "fallbacks": "default"}
    with client(key) as c:
        def once(more):
            with c.beta.messages.stream(model=name, max_tokens=LONGEST, system=system, output_config=output,
                                        messages=[{"role": "user", "content": content}], **more) as stream:
                for _ in stream:
                    box["message"] = stream.current_message_snapshot
                    if stop.is_set():
                        return None
                return stream.get_final_message()
        try:
            message = once(more)
        except anthropic.BadRequestError:
            if not more:
                raise
            message = once({})    # in case this account can't use the beta
    if message is None:
        return None
    box["message"] = message
    if message.stop_reason != "end_turn":    # without any reason the connection was cut
        kind = STOPPED.get(message.stop_reason, "down")
        raise Trouble(kind, SAYS[kind])
    text = next((b.text for b in reversed(message.content) if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError:
        return None


STOPPED = {"refusal": "refused", "max_tokens": "cut", "model_context_window_exceeded": "cut", "schema_enforcement_failed": "schema"}
