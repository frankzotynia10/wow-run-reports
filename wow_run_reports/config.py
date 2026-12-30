"""Local settings. config.json is never committed because it holds the webhook address."""
import json
import os
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "config.json")
DEFAULTS = {
    "log_dir": "D:/battle.net/World of Warcraft/_forever_/Logs",
    "discord_webhook_url": "",
    "outside_minutes": 10,
    "stale_minutes": 30,
    "claude_path": "",
    "claude_model": "",
    "browser_path": "",
    "data_dir": "",
}
DISCORD_HOSTS = ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com")


class ConfigError(Exception):
    pass


def load(path=PATH):
    data = dict(DEFAULTS)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:    # Windows editors may add a byte order mark
                loaded = json.load(f)
        except ValueError:
            # The original error could quote part of the file, so it is not passed on.
            raise ConfigError("config.json is not valid JSON. Use / instead of \\ in folder names.") from None
        if not isinstance(loaded, dict):
            raise ConfigError("config.json must hold one { } object")
        data.update({k: v for k, v in loaded.items() if k in DEFAULTS})
    for k in ("outside_minutes", "stale_minutes"):
        if isinstance(data[k], bool) or not isinstance(data[k], (int, float)) or data[k] <= 0:
            raise ConfigError(f"{k} must be a number above zero")
    for k, v in data.items():
        if isinstance(DEFAULTS[k], str) and not isinstance(v, str):
            raise ConfigError(f"{k} must be text in quotes")
        if isinstance(v, str) and any(ord(c) < 32 for c in v):
            raise ConfigError(f"{k} has a broken character in it. Use / instead of \\ in folder names.")
    url = data["discord_webhook_url"].strip()
    data["discord_webhook_url"] = url
    if url:
        try:
            u = urllib.parse.urlsplit(url)
            ok = u.scheme == "https" and u.hostname in DISCORD_HOSTS and "/webhooks/" in u.path and " " not in url
        except ValueError:
            ok = False
        if not ok:
            raise ConfigError("discord_webhook_url is not a Discord webhook address")
    data["data_dir"] = data["data_dir"] or os.path.join(ROOT, "data")
    return data
