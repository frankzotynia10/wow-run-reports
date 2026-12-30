"""Loads rules/*.md. The format is described in rules/README.md."""
import datetime
import os
import re

ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LOCAL_SOURCES = ("combat log", "tooltip", "player")
FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rules")


def parse(text, where=""):
    """Returns (rules, problems). A rule with a problem is left out."""
    rules, problems = [], []
    for block in re.split(r"(?m)^## ", text.lstrip("\ufeff").replace("\r\n", "\n"))[1:]:
        head, _, body = block.partition("\n")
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


def load(folder=FOLDER):
    """Returns ({file name without .md: [rules]}, problems)."""
    files, problems, seen = {}, [], {}
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".md") or name.lower() == "readme.md":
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
        files[name[:-3]] = kept
    return files, problems


def for_spec(files, cls, spec):
    return (files.get(f"{cls}-{spec}", []) if spec else []) + files.get(cls, []) if cls else []
