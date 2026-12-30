"""Loads rules/*.md. The format is described in rules/README.md."""
import datetime
import os
import re

from . import classes, config

# hunter, druid-bear and so on. A file with another name is never used for a player.
SCOPES = {*classes.CLASS_SPELLS, *(f"{c}-{s}" for c, specs in classes.SPEC_SPELLS.items() for s in specs)}
ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LOCAL_SOURCES = ("combat log", "tooltip", "player")
FOLDER = os.path.join(config.ROOT, "rules")    # these ship with the program
OWN = os.path.join(config.HOME, "rules")       # the user's; the same folder when running from source
OWN_README = """\
Your own rules for WoW run reports go in this folder. Updates never change it.

The program has its own rules. A rule here with the same id is used instead of the program's, and a rule
with a new id is added. Rules that you do not have here keep coming from the program, so only copy what
you want to change.

Make a text file named after the class, or the class and spec, that ends in .md: hunter.md or
druid-bear.md. A new rule is used for that class or spec. A rule that replaces one of the program's is
used for the same players as before, whatever the file is called. The program's own files are good examples:

  {folder}

How a rule is written: https://github.com/frankzotynia10/wow-run-reports/blob/main/rules/README.md

The files are read again for every report. To look for mistakes, run this in a terminal:

  "{program}" check-rules
"""


def blocks(text):
    """The text of each rule, from its ## line on. What comes before the first one is a note."""
    return re.split(r"(?m)^(?=## )", text.lstrip("\ufeff").replace("\r\n", "\n"))[1:]


def parse(text, where=""):
    """Returns (rules, problems). A rule with a problem is left out."""
    rules, problems = [], []
    for block in blocks(text):
        head, _, body = block[3:].partition("\n")
        rule = {"id": head.strip(), "status": "", "source": "", "checked": "", "spells": [], "values": {}, "text": ""}
        errors = [] if ID.match(rule["id"]) else ["the id may only have lower case letters, digits and hyphens"]
        lines = body.split("\n")
        while lines and lines[0].strip():
            line = lines.pop(0)
            name, sep, value = (x.strip() for x in line.partition(":"))
            if not sep or not value:
                errors.append(f"cannot read the line '{line.strip()}'; is the blank line before the text missing?")
            elif name in ("status", "source", "checked"):
                rule[name] = value
            elif name == "spells":
                rule["spells"] = [s.strip() for s in value.split(",") if s.strip()]
            elif name.startswith("value ") and ID.match(name[6:].strip()):
                rule["values"][name[6:].strip()] = value
            else:
                errors.append(f"unknown line '{name}'")
        rule["text"] = " ".join(" ".join(lines).split())
        if rule["status"] not in ("confirmed", "unconfirmed"):
            errors.append("status must be confirmed or unconfirmed")
        if rule["source"] not in LOCAL_SOURCES and not re.match(r"https?://\S+$", rule["source"]):
            errors.append("source must be a web address, 'combat log', 'tooltip' or 'player'")
        try:
            datetime.date.fromisoformat(rule["checked"])
        except ValueError:
            errors.append("checked must be a date like 2026-12-29")
        if not rule["text"]:
            errors.append("the rule has no text")
        if errors:
            problems += [f"{where}: {rule['id']}: {e}" for e in errors]
        else:
            rules.append(rule)
    return rules, problems


def load(folder=None):
    """Returns ({file name in lower case without .md: [rules]}, problems).

    Without a folder: the program's rules with the user's on top. A rule of the user's takes the place of the program's
    rule with the same id, in whatever file it is.
    """
    files, problems = _read(folder or FOLDER)
    problems += _never_used(files)
    if folder:
        return files, problems
    if os.path.normcase(os.path.abspath(OWN)) == os.path.normcase(os.path.abspath(FOLDER)):
        return files, problems
    own, bad = _read(OWN)
    mine = {r["id"]: r for found in own.values() for r in found}
    shipped = {r["id"] for found in files.values() for r in found}
    files = {name: [mine.get(r["id"], r) for r in found] for name, found in files.items()}
    new = {name: [r for r in found if r["id"] not in shipped] for name, found in own.items()}
    for name, found in new.items():
        if found:
            files[name] = found + files.get(name, [])
    return files, problems + [f"your {p}" for p in bad + _never_used(new)]


def _never_used(files):
    return [f"{name}.md: {r['id']}: never used, because the file is not named after a class or spec, such as hunter.md "
            "or druid-bear.md" for name, found in files.items() if name not in SCOPES for r in found]


def prepare_own():
    """Makes the user's folder, with a note in it that says what it is for."""
    if OWN == FOLDER:
        return
    os.makedirs(OWN, exist_ok=True)
    text = OWN_README.format(folder=FOLDER, program=os.path.join(os.path.dirname(config.ROOT), "wrr.exe"))
    with open(os.path.join(OWN, "README.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def _read(folder):
    files, problems, seen = {}, [], {}
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.lower().endswith(".md") or name.lower() == "readme.md":
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                rules, bad = parse(f.read(), name)
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"{name}: cannot be read ({type(e).__name__})")
            continue
        problems += bad
        if not rules and not bad:
            problems.append(f"{name}: no rules found")
        kept = []
        for r in rules:
            if r["id"] in seen:
                problems.append(f"{name}: {r['id']}: already used in {seen[r['id']]}")
            else:
                seen[r["id"]] = name
                kept.append(r)
        files.setdefault(name[:-3].lower(), []).extend(kept)
    return files, problems


def written(rule):
    """The rule in the format of the files."""
    lines = [f"## {rule['id']}", f"status: {rule['status']}", f"source: {rule['source']}", f"checked: {rule['checked']}"]
    lines += [f"spells: {', '.join(rule['spells'])}"] if rule["spells"] else []
    lines += [f"value {name}: {value}" for name, value in rule["values"].items()]
    return "\n".join(lines) + f"\n\n{rule['text']}\n"


def find(id):
    """(the rule that is in use, the file it belongs to without .md), or (None, "")."""
    return next(((r, name) for name, found in load()[0].items() for r in found if r["id"] == id), (None, ""))


class RuleError(Exception):
    """Safe to print."""


def put(rule, scope):
    """Writes one rule to the user's folder, in the place of the one with the same id. Everything else in the file stays
    as it was, and if that cannot be made sure nothing is written. scope: the file a new rule goes in, without .md."""
    text = written(rule)
    if parse(text) != ([rule], []):
        raise RuleError("the rule is not in the right format")
    os.makedirs(OWN, exist_ok=True)
    names = [n for n in sorted(os.listdir(OWN)) if n.lower().endswith(".md") and n.lower() != "readme.md"]
    contents = {}
    for name in names:
        try:
            with open(os.path.join(OWN, name), encoding="utf-8", newline="") as f:
                contents[name] = f.read()
        except (OSError, UnicodeDecodeError):    # load() skips this file as well
            if name.lower() == f"{scope}.md":
                raise RuleError(f"{name} in your rules folder can't be read") from None
    holds = lambda name: any(r["id"] == rule["id"] for r in parse(contents[name])[0])
    name = next(filter(holds, contents), None) or next((n for n in contents if n.lower() == f"{scope}.md"), f"{scope}.md")
    old = contents.get(name, "")
    ends = "\r\n" if "\r\n" in old else "\n"
    mark = "\ufeff" if old.startswith("\ufeff") else ""    # Windows editors may add it
    parts = re.split(r"(?m)^(?=## )", old.removeprefix(mark))
    # The block that counts is the first good one with this id, or else one with a mistake in it.
    same = [i for i, part in enumerate(parts) if part[:3] == "## " and part[3:].partition("\n")[0].strip() == rule["id"]]
    at = next((i for i in same if parse(parts[i])[0]), same[0] if same else None)
    text = text.replace("\n", ends)
    if at is None:
        if old and not old.endswith("\n"):
            parts.append(ends)
        parts.append((ends if old.strip() else "") + text)
    else:
        parts[at] = text + (ends if at < len(parts) - 1 else "")
    new = mark + "".join(parts)
    others = lambda text: [r for r in parse(text)[0] if r["id"] != rule["id"]]
    if others(new) != others(old) or rule not in parse(new)[0]:
        raise RuleError(f"{name} in your rules folder has a mistake in it. Run check-rules")
    path = os.path.join(OWN, name)
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def for_spec(files, cls, spec):
    return (files.get(f"{cls}-{spec}", []) if spec else []) + files.get(cls, []) if cls else []
