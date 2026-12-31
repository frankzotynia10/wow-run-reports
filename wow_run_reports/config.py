"""Where things are, and the settings. config.json is never committed because it holds secrets: the webhook, the bot token, the API key."""
import json
import os
import re
import sys
import urllib.parse

from . import api

FROZEN = bool(getattr(sys, "frozen", False))    # the installed app, not the source code
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))    # what ships with the program
NAME = "WoW run reports"
# Everything of the user's own. Updates replace the program folder, so for the installed app this is somewhere else.
# The installer (installer/setup.iss) uses the same folder name.
# On a server, WRR_HOME names the folder for config.json, the data and your own rules, such as a volume of a container.
HOME = os.environ.get("WRR_HOME") or (
    os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), NAME) if FROZEN else ROOT)
ENV = "WRR_"    # WRR_DISCORD_WEBHOOK_URL and so on: a setting from the environment wins over config.json
PATH = os.path.join(HOME, "config.json")
DEFAULTS = {
    "log_dir": "D:/battle.net/World of Warcraft/_forever_/Logs",
    "discord_webhook_url": "",
    "discord_bot_token": "",
    "bot_questions_per_day": 30,
    "claude_api_key": "",
    "claude_api_model": api.MODEL,
    "outside_minutes": 10,
    "stale_minutes": 30,
    "claude_path": "",
    "claude_model": "",
    "browser_path": "",
    "data_dir": "",
    "weekly_digest": True,
    "database_url": "",
    "delete_logs_after_days": 0,
    "server": "",
}
DISCORD_HOSTS = ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com")


class ConfigError(Exception):
    """Safe to print: never holds the webhook address, the bot token or the API key."""


def read(path=None):
    """What the file says, on top of the defaults, not checked any further."""
    data = dict(DEFAULTS)
    path = path or PATH
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:    # Windows editors may add a byte order mark
                loaded = json.load(f)
        except ValueError:
            # The original error could quote part of the file, so it is not passed on.
            raise ConfigError("config.json is not valid JSON. Use / instead of \\ in folder names.") from None
        except OSError as e:
            raise ConfigError(f"config.json cannot be read ({type(e).__name__})") from None
        if not isinstance(loaded, dict):
            raise ConfigError("config.json must hold one { } object")
        data.update({k: v for k, v in loaded.items() if k in DEFAULTS})
    data.update(from_environment())
    return data


def from_environment(environ=None):
    """Settings given as WRR_<NAME>. A container gets its secrets this way, so they need not be in a file."""
    found = {}
    for k, default in DEFAULTS.items():
        text = (os.environ if environ is None else environ).get(ENV + k.upper())
        if text is None:
            continue
        try:
            if isinstance(default, bool):
                found[k] = {"true": True, "1": True, "yes": True, "false": False, "0": False, "no": False}[text.strip().lower()]
            elif isinstance(default, int):
                found[k] = float(text) if "." in text else int(text)
            else:
                found[k] = text
        except (KeyError, ValueError):
            raise ConfigError(f"{ENV}{k.upper()} in the environment is not a {'number' if isinstance(default, int) else 'true or false'}") \
                from None
    return found


def check(data):
    """Raises ConfigError if a value cannot be used."""
    for k in ("outside_minutes", "stale_minutes"):
        if isinstance(data[k], bool) or not isinstance(data[k], (int, float)) or data[k] <= 0:
            raise ConfigError(f"{k} must be a number above zero")
    if type(data["bot_questions_per_day"]) is not int or not 0 <= data["bot_questions_per_day"] <= 1000:
        raise ConfigError("bot_questions_per_day must be a whole number from 0 to 1000")
    if type(data["delete_logs_after_days"]) is not int or not 0 <= data["delete_logs_after_days"] <= 3650:
        raise ConfigError("delete_logs_after_days must be a whole number of days, or 0 to never delete a log")
    if not isinstance(data["weekly_digest"], bool):
        raise ConfigError("weekly_digest must be true or false")
    for k, v in data.items():
        if isinstance(DEFAULTS[k], str) and not isinstance(v, str):
            raise ConfigError(f"{k} must be text in quotes")
        if isinstance(v, str) and any(ord(c) < 32 for c in v):
            raise ConfigError(f"{k} has a broken character in it. Use / instead of \\ in folder names.")
    data["discord_webhook_url"] = data["discord_webhook_url"].strip()
    data["discord_bot_token"] = data["discord_bot_token"].strip()
    data["claude_api_key"] = data["claude_api_key"].strip()
    if data["discord_webhook_url"] and not is_webhook(data["discord_webhook_url"]):
        raise ConfigError("discord_webhook_url is not a Discord webhook address")
    if data["claude_api_key"] and not api.is_key(data["claude_api_key"]):
        raise ConfigError("claude_api_key is not a Claude API key. It should start with sk-ant-api")
    data["server"] = data["server"].strip()
    if data["server"]:
        from . import client
        try:
            client.parse_target(data["server"])
        except ValueError as e:
            raise ConfigError(str(e)) from None
    data["database_url"] = data["database_url"].strip()
    if data["database_url"]:
        from . import trends
        try:
            trends.parse_url(data["database_url"])
        except ValueError as e:
            raise ConfigError(str(e)) from None
    return data


def is_webhook(url):
    try:
        u = urllib.parse.urlsplit(url)
        return u.scheme == "https" and u.hostname in DISCORD_HOSTS and "/webhooks/" in u.path and " " not in url
    except ValueError:
        return False


def is_token(text):
    """The shape of a bot token: three parts with dots in between."""
    return bool(re.fullmatch(r"[\w-]{18,}\.[\w-]{4,}\.[\w-]{20,}", text, re.A))


def load(path=None):
    path = path or PATH
    data = check(read(path))
    data["data_dir"] = data["data_dir"] or default_data(path)
    return data


def default_data(path=None): return os.path.join(os.path.dirname(path or PATH), "data")


def data_dir():
    """The data folder, also when config.json has a mistake in it."""
    try:
        return load()["data_dir"]
    except ConfigError:
        return default_data()


def save(data, path=None):
    """Raises ConfigError or OSError. Writes to one side first, so a crash never leaves half a file."""
    path = path or PATH
    data = check({k: data[k] for k in DEFAULTS})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)
