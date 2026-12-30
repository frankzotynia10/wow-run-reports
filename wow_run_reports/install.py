"""What the installer has the program do: first settings, and taking over from a setup that ran from a git clone.

The installer hands over its answers in a file of "name=value" lines, because a command line can end up in a log and
one of the answers is the webhook address. The file is emptied at once. The text to show goes in a second file, so the
installer can never take the answers for it.
"""
import hashlib
import json
import os
import shutil
import struct

from . import config, desktop, rules, service

STOP_OLD = 3600    # an old watcher that is making a review finishes that first
# Rules as they were published before 1.0.0. In an old clone they are not the user's edits.
PUBLISHED = {"0f64336820e1", "1d3131a78788", "d6987962aba8", "eeb499072242", "87ef804143fa", "dffa4a56ce32", "b082c8b919f2",
             "340781103c67"}


class InstallError(Exception):
    """Safe to print."""


def run(answers_file, result_file, checks, sleep=None):
    """checks: returns the lines about Claude Code, Edge and so on. Returns the exit code."""
    with open(answers_file, encoding="utf-8-sig") as f:
        answers = dict(line.rstrip("\r\n").split("=", 1) for line in f if "=" in line)
    write(answers_file, "")
    try:
        text = set_up(answers, **({"sleep": sleep} if sleep else {}))
    except (InstallError, config.ConfigError) as e:
        write(result_file, str(e), "utf-8-sig")
        return 1
    except Exception as e:
        write(result_file, f"Something unexpected went wrong ({service.describe(e)}).", "utf-8-sig")
        return 1
    if answers.get("first") == "1":
        text += checks()
    write(result_file, "\n".join(text), "utf-8-sig")
    return 0


def write(file, text, encoding="utf-8"):    # the installer only sees that a file is UTF-8 by the mark at its start
    with open(file, "w", encoding=encoding) as f:
        f.write(text)


def set_up(answers, **more):
    """Settings that are already there always stay as they are. Returns lines for the user."""
    text = []
    new = not os.path.exists(config.PATH)
    shortcut = answers.get("old_shortcut", "")
    old = os.path.expandvars(working_folder(shortcut)) if shortcut else ""
    if old and os.path.isfile(os.path.join(old, "wrr.py")):
        text += take_over(old, new, **more) + repoint(os.path.join(old, "Review latest run.lnk"), answers.get("button", ""))
    elif new and answers.get("config_file"):    # for an installation without questions
        if not os.path.isfile(answers["config_file"]):
            raise InstallError(f"The settings file was not found: {answers['config_file']}")
        config.save(config.load(answers["config_file"]) | {"data_dir": ""})
    elif new:
        folder = answers.get("log_dir", "").strip().strip('"').replace("\\", "/")
        config.save({**config.DEFAULTS, "log_dir": folder or config.DEFAULTS["log_dir"],
                     "discord_webhook_url": answers.get("webhook", "").strip()})
    if shortcut:    # last, so a second try still finds the old setup
        os.remove(shortcut)
    if "sign_in" in answers:
        desktop.start_at_sign_in(answers["sign_in"] == "1")
    rules.prepare_own()
    return text


def working_folder(shortcut):
    """The "Start in" folder of a .lnk file, or "". The format: [MS-SHLLINK] on learn.microsoft.com."""
    try:
        with open(shortcut, "rb") as f:
            data = f.read()
        size, flags = struct.unpack_from("<I16xI", data)
        if size != 76:
            raise ValueError
        at = size
        if flags & 1:       # list of ids
            at += 2 + struct.unpack_from("<H", data, at)[0]
        if flags & 2:       # link info
            at += struct.unpack_from("<I", data, at)[0]
        width, code = (2, "utf-16-le") if flags & 0x80 else (1, "mbcs" if desktop.WINDOWS else "latin-1")
        for flag in (4, 8, 16):    # name, relative path, working folder
            if flags & flag:
                end = at + 2 + width * struct.unpack_from("<H", data, at)[0]
                text, at = data[at + 2:end].decode(code), end
                if flag == 16:
                    return text.rstrip("\0")
        return ""
    except (OSError, ValueError, struct.error):
        # Removing it unread could leave the old watcher running next to the new one.
        raise InstallError(f"The shortcut of the old setup could not be read, so it was left alone: {shortcut}. "
                           "Delete it, sign out of Windows and back in, then run the installer again.") from None


def take_over(old, new, **more):
    """Stops the watcher of a git clone and copies what it knows. The clone stays as it is."""
    old_config = os.path.join(old, "config.json")
    try:
        settings = config.load(old_config)
        data = settings["data_dir"]
    except config.ConfigError:
        settings, data = None, config.default_data(old_config)
    if not os.path.isabs(data):
        data = os.path.join(old, data)
    lock = None
    if os.path.exists(os.path.join(data, "watcher.lock")):
        lock = service.stop_watcher(data, STOP_OLD, **more)
        if not lock:
            raise InstallError("The old watcher did not stop. Sign out of Windows and back in, then run the installer again.")
    try:
        if not new:
            return ["The old setup in the git folder was stopped. Your settings here were kept."]
        copy_data(data, os.path.join(config.HOME, "data"))
        kept = copy_rules(os.path.join(old, "rules"))
        # Last, because from then on the new setup counts as complete.
        config.save({**(settings or config.DEFAULTS), "data_dir": ""})
    finally:
        if lock:
            lock.release()
    text = [f"The settings, the queue and the history of the old setup were taken over from {old}."]
    if not settings:
        text = ["The queue and the history of the old setup were taken over, but its config.json could not be read. "
                "Open Settings from the tray icon and fill them in."]
    if kept:
        text.append(f"Rules you had changed, now in your own rules folder: {', '.join(kept)}.")
    text.append("That folder is no longer used.")
    return text


def repoint(old, new):
    """Puts a copy of the new shortcut in the place of the clone's own one.

    That one can be behind a Stream Deck button, and would keep starting the old program, which posts a second review.
    The button only knows where the shortcut is, so it keeps working.
    """
    if not os.path.exists(old):
        return []
    try:
        shutil.copyfile(new, old + ".tmp")
        os.replace(old + ".tmp", old)
        return ["The shortcut \"Review latest run\" in it now opens the installed program, so a Stream Deck button that uses it "
                "keeps working."]
    except OSError:
        return [f"PROBLEM The shortcut {old} could not be changed. It still opens the old program, which posts reviews twice. "
                "Delete it. If a Stream Deck button uses it, choose \"Review latest run\" from the Start menu there instead."]


def copy_data(old, new):
    os.makedirs(new, exist_ok=True)
    for name in ("history", "work"):
        if os.path.isdir(os.path.join(old, name)):
            shutil.copytree(os.path.join(old, name), os.path.join(new, name), dirs_exist_ok=True)
    state = os.path.join(old, "state.json")
    if os.path.exists(state):    # holds what was already posted, so it must not be lost on the way
        shutil.copyfile(state, os.path.join(new, "state.json.tmp"))
        os.replace(os.path.join(new, "state.json.tmp"), os.path.join(new, "state.json"))


def fingerprint(rule): return hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()[:12]


def copy_rules(old):
    """Copies the rules that say something else than the program's own. Line ends, spaces and notes do not count.

    A rule with a mistake in it is copied as well, so check-rules can point at it. Returns the ids.
    """
    own = {r["id"]: r for found in rules.load(rules.FOLDER)[0].values() for r in found}
    kept = []
    for name in sorted(os.listdir(old)) if os.path.isdir(old) else []:
        if not name.lower().endswith(".md") or name.lower() == "readme.md":
            continue
        with open(os.path.join(old, name), encoding="utf-8-sig", errors="replace") as f:
            blocks = rules.blocks(f.read())
        changed = []
        for block in blocks:
            found = rules.parse(block)[0]
            if found and (found[0] == own.get(found[0]["id"]) or fingerprint(found[0]) in PUBLISHED):
                continue
            changed.append(block.strip() + "\n")
            kept.append(block[3:].partition("\n")[0].strip())
        if changed:
            os.makedirs(rules.OWN, exist_ok=True)
            write(os.path.join(rules.OWN, name), "\n".join(changed))
    return kept
