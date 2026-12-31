"""Builds the HTML page and prints it to PDF with Edge. Follows the Mayfair Labs brand guide, light version for print."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from html import escape as esc

from . import process

BRAND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "brand")
TIMEOUT = 120

# Colors from the brand guide's tokens.json: door, railing, portland, mist. Sizes are for print.
CSS = """
@page { size: Letter; margin: 17mm 18mm 18mm; background: #f4f4f4;
  @bottom-right { content: counter(page) " / " counter(pages); font: 8pt "Segoe UI", system-ui, sans-serif; color: #5d6268; } }
* { box-sizing: border-box; }
html { background: #f4f4f4; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; color: #17181a; font: 10.5pt/1.5 "Segoe UI", system-ui, "Open Sans", sans-serif; }
h1, h2 { font-family: Bahnschrift, "DIN Alternate", "Segoe UI", sans-serif; font-weight: 600; line-height: 1.2; }
h1 { font-size: 21pt; margin: 0 0 1mm; }
h2 { font-size: 15pt; margin: 9mm 0 2.5mm; }
h3 { font-size: 10.5pt; font-weight: 600; margin: 4mm 0 1.5mm; }
h1, h2, h3 { break-after: avoid; break-inside: avoid; }
p { margin: 0 0 2.5mm; orphans: 3; widows: 3; }
.logo { display: block; height: 12mm; margin: 0 0 5mm; }
hr { border: 0; border-top: 1px solid #5d6268; margin: 0 0 6mm; }
.date { color: #5d6268; margin-bottom: 0; }
ul, ol { margin: 0; padding-left: 6mm; }
li { margin: 0 0 1.5mm; padding-left: 1mm; break-inside: avoid; }
li:first-child { break-before: avoid; }
li b { font-weight: 600; }
.lead { break-after: avoid; }
small { color: #5d6268; font-size: 8.5pt; }
.keep { break-inside: avoid; }
table { width: 100%; border-collapse: collapse; margin: 3mm 0 4mm; font-size: 9.5pt; line-height: 1.4; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
th, td { border: 1px solid #bfc1c1; padding: 1.8mm 2.4mm; text-align: left; vertical-align: top; }
th { font-weight: 600; border-bottom-color: #5d6268; }
td.num { white-space: nowrap; }
.todo { list-style: none; padding-left: 0; }
.todo li { padding-left: 7mm; position: relative; }
.todo li::before { content: ""; position: absolute; left: 0.5mm; top: 1mm; width: 3.4mm; height: 3.4mm;
  border: 1px solid #5d6268; border-radius: 0.8mm; }
footer { border-top: 1px solid #5d6268; margin-top: 8mm; padding-top: 3mm; color: #5d6268; font-size: 9pt; break-inside: avoid; }
"""

RAID_CSS = """
.stats { display: flex; border: 1px solid #bfc1c1; margin: 5mm 0 0; break-inside: avoid; }
.stats div { flex: 1; padding: 2.5mm 3mm; border-left: 1px solid #bfc1c1; color: #5d6268; font-size: 8.5pt; line-height: 1.3; }
.stats div:first-child { border-left: 0; }
.stats b { display: block; color: #17181a; font: 600 15pt/1.2 Bahnschrift, "DIN Alternate", "Segoe UI", sans-serif; }
.notes { columns: 2; column-gap: 8mm; font-size: 9.5pt; line-height: 1.45; }
.notes > div { break-inside: avoid; padding-bottom: 3.5mm; }
.notes h4 { margin: 0; font-size: 9.5pt; font-weight: 600; }
.notes h4 small { font-weight: 400; }
.notes p { margin: 0 0 1mm; }
.notes p b { font-weight: 600; }
.notes .todo li { margin-bottom: 2mm; }
"""


class RenderError(Exception):
    """Safe to print and to post."""


def title(facts):
    return f"{re.sub(r'^The ', '', facts['dungeon'])} {'raid' if facts.get('raid') else 'run'} review, {facts['short_date']}"


def _table(head, rows, nowrap=()):
    """A cell is text, or (text, smaller text under it)."""
    show = lambda c: f"{esc(c[0])}<br><small>{esc(c[1])}</small>" if isinstance(c, tuple) else esc(str(c))
    cells = lambda tag, row: "".join(
        f"<{tag}{' class=num' if tag == 'td' and i in nowrap else ''}>{show(c)}</{tag}>" for i, c in enumerate(row))
    body = "".join(f"<tr>{cells('td', r)}</tr>" for r in rows)
    whole = " class=keep" if len(rows) <= 6 else ""    # short tables stay on one page
    return f"<table{whole}><thead><tr>{cells('th', head)}</tr></thead><tbody>{body}</tbody></table>"


def html(facts, report, comparison=None):
    """Everything that comes from the log or the writer goes through esc()."""
    if facts.get("raid"):
        return _page(facts, _raid(facts, report, comparison), CSS + RAID_CSS)
    sections = {p["player"]: p for p in report["players"]}
    # Tank, healer, then damage, most damage first.
    order = sorted(facts["players"], key=lambda p: {"tank": 0, "healer": 1}.get(p["role"], 2))
    names = {p["key"]: p["name"] for p in facts["players"]}
    out = [*_top(facts), "<h2>Summary</h2>", f"<p>{esc(report['summary'])}</p>"]
    if facts["recorder"]:
        out.append(f"<p>Everything here comes from {esc(facts['recorder'])}’s combat log, counting only time inside the dungeon.</p>")
    out.append(_table(["Player", "Role", "Share of damage", "Share on bosses", "Biggest fix"],
                      [[p["name"] + (" (+ pet)" if p["pet"] else ""), p["role_label"], p["share"], p["boss_share"],
                        sections[p["key"]]["change"][0]["todo"]] for p in facts["players"]], (0,)))

    if comparison:
        out += ["<h2>Since last time</h2>", f"<p>{esc(report['since_last_time'])}</p>"]
        out.append(_table(["", comparison["date"], facts["short_date"]], comparison["rows"], (1, 2)))
        if comparison["fixes"]:
            out.append("<h3>Fixes from last time</h3>")
            out.append(_table(["Player", "Fix", comparison["date"], facts["short_date"], "Result"],
                              [[f["player"], (f["fix"], _measure(f["label"])), f["last"], f["now"], f["result"]]
                               for f in comparison["fixes"]], (0, 4)))

    for p in order:
        s = sections[p["key"]]
        role = p["role_label"][0].lower() + p["role_label"][1:]
        out.append(f"<h2>{esc(p['name'])} ({esc(role)})</h2><p class=lead>{esc(s['opening'])}</p>")
        out.append("<h3>What’s working</h3><ul>" + "".join(f"<li>{esc(i['text'])}</li>" for i in s["working"]) + "</ul>")
        out.append("<h3>What to change</h3><ol>" + "".join(
            f"<li><b>{esc(_stop(i['title']))}</b> {esc(i['text'])}</li>" for i in s["change"]) + "</ol>")

    bosses = {b["boss"]: b for b in report["bosses"]}
    for b in facts["bosses"]:
        if b["key"] not in bosses:
            continue
        s = bosses[b["key"]]
        tank, healer = names.get(facts["tank"]), names.get(facts["healer"])
        head, keys = ["Attempt", "Result", "Length"], ["label", "result", "length"]
        if tank:
            head += [f"Damage on {tank}", f"Healing on {tank}", f"{tank}’s cooldowns"]
            keys += ["taken", "healed", "cooldowns"]
        if healer:
            head.append(f"{healer}’s first heal")
            keys.append("first_heal")
        # The heading stays with the table unless there are too many attempts for one page.
        keep = "keep" if len(b["attempts"]) <= 6 else ""
        out.append(f"<div class='{keep}'><h2>{esc(b['name'])}</h2><p>{esc(s['opening'])}</p>" +
                   _table(head, [[a.get(k, "") for k in keys] for a in b["attempts"]], (0, 1, 2)) + "</div>")
        out.append(f"<p>{esc(s['after'])}</p><h3>Plan for next time</h3><ul>" +
                   "".join(f"<li>{esc(i['text'])}</li>" for i in s["plan"]) + "</ul>")

    lists = [f"<h3>{esc(p['name'])}</h3><ul class=todo>" + "".join(
        f"<li>{esc(i['todo'])}</li>" for i in sections[p["key"]]["change"]) + "</ul>" for p in order]
    lists[-1] += _footer(facts)
    lists[0] = "<h2>Before the next run</h2>" + lists[0]
    # The heading stays with the first list, and the footer with the last one.
    out += [f"<div class=keep>{x}</div>" for x in lists]
    return _page(facts, out)


def _top(facts):
    with open(os.path.join(BRAND, "logo-on-light.svg"), encoding="utf-8") as f:
        logo = f.read().replace("<svg ", '<svg class="logo" ', 1)
    return [logo, "<hr>", f"<h1>{esc(title(facts))}</h1>", f"<p class=date>{esc(facts['date'])}</p>"]


def _footer(facts):
    source = f"{esc(facts['recorder'])}’s combat log" if facts["recorder"] else "the combat log"
    return f"<footer>Mayfair Labs · Prepared from {source} of {esc(facts['date'])}.</footer>"


def _page(facts, out, css=CSS):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{esc(title(facts))}</title>'
            f"<style>{css}</style></head><body>{''.join(out)}</body></html>")


GROUPS = (("tank", "Tanks"), ("healer", "Healers"), ("damage", "Damage"))


def _raid(facts, report, comparison):
    """The raid and its bosses first, then a table for each role and a short note for each player."""
    f = facts["facts"]
    text = lambda id: f[id]["text"] if id in f else ""
    num = lambda *ids: f"{sum(f[id]['num'] for id in ids if id in f):,}"
    sections = {p["player"]: p for p in report["players"]}
    groups = [(name, [p for p in facts["players"] if p["role"] == role]) for role, name in GROUPS]
    groups = [(name, people) for name, people in groups if people]
    who = lambda p: p["name"] + (" (+ pet)" if p["pet"] else "")

    out = _top(facts)
    stats = [(text("run.minutes").replace(" minutes", " min").replace(" minute", " min"), "inside"),
             (f"{num('run.bosses_killed')} of {num('run.bosses_pulled')}", "bosses killed"),
             (num("run.wipes"), "wipes"), (num("run.deaths"), "deaths"), (num("run.players"), "players")]
    out.append("<div class=stats>" + "".join(f"<div><b>{esc(n)}</b>{esc(what)}</div>" for n, what in stats) + "</div>")
    out += ["<h2>Summary</h2>", f"<p>{esc(report['summary'])}</p>"]
    if facts["recorder"]:
        out.append(f"<p>Everything here comes from {esc(facts['recorder'])}’s combat log, counting only time inside the raid.</p>")
    out.append("<h2>Bosses</h2>")
    out.append(_table(["Boss", "Result", "Attempts", "Length of the kill", "Deaths, all attempts"],
                      [[b["name"], "Killed" if b["killed"] else f"Best wipe at {b['best']}" if b["best"] else "Not killed",
                        str(len(b["attempts"])), b["kill_length"], str(b["deaths"])] for b in facts["bosses"]], (1, 2, 3, 4)))

    if comparison:
        out += ["<h2>Since last time</h2>", f"<p>{esc(report['since_last_time'])}</p>"]
        out.append(_table(["", comparison["date"], facts["short_date"]], comparison["rows"], (1, 2)))
        changed = [x for x in comparison["fixes"] if x["result"] != "About the same"]
        if comparison["fixes"]:
            out.append("<h3>Fixes from last time</h3>")
            if changed:
                out.append(_table(["Player", "Fix", comparison["date"], facts["short_date"], "Result"],
                                  [[x["player"], (x["fix"], _measure(x["label"])), x["last"], x["now"], x["result"]] for x in changed], (0, 4)))
            same = [x["player"] for x in comparison["fixes"] if x not in changed]
            if same:
                out.append(f"<p>About the same as last time: {esc(', '.join(same))}.</p>")

    written = {b["boss"]: b for b in report["bosses"]}
    for b in facts["bosses"]:
        if b["key"] not in written:
            continue
        s = written[b["key"]]
        keep = "keep" if len(b["attempts"]) <= 6 else ""
        out.append(f"<div class='{keep}'><h2>{esc(b['name'])}</h2><p>{esc(s['opening'])}</p>" +
                   _table(["Attempt", "Result", "Length", "Boss health left", "Deaths", "First to die", "Most common last hits"],
                          [[a.get(k, "") for k in ("label", "result", "length", "health", "deaths", "first", "killed_by")]
                           for a in b["attempts"]], (0, 1, 2)) + "</div>")
        out.append(f"<p>{esc(s['after'])}</p><h3>Plan for next time</h3><ul>" +
                   "".join(f"<li>{esc(i['text'])}</li>" for i in s["plan"]) + "</ul>")

    columns = {
        "Tanks": (["Enemy swings faced", "Damage taken", "Share of damage", "Deaths"],
                  lambda k: [text(f"{k}.melee_share"), text(f"{k}.taken"), text(f"{k}.share"), num(f"{k}.deaths")]),
        "Healers": (["Share of healing", "Overhealing", "Effects removed", "Deaths"],
                    lambda k: [text(f"{k}.healing_share"), text(f"{k}.overheal"), num(f"{k}.dispels"), num(f"{k}.deaths")]),
        "Damage": (["Share of damage", "Share on bosses", "Casts stopped", "Deaths"],
                   lambda k: [text(f"{k}.share"), text(f"{k}.boss_share"), num(f"{k}.stops_confirmed", f"{k}.stops_inferred"), num(f"{k}.deaths")])}
    out.append("<h2>The raid</h2>")
    for name, people in groups:
        head, cells = columns[name]
        if name == "Healers":
            people.sort(key=lambda p: -f.get(f"{p['key']}.healing_share", {"num": 0})["num"])
        elif name == "Tanks":
            people.sort(key=lambda p: -f.get(f"{p['key']}.melee_share", {"num": 0})["num"])
        out.append(f"<h3>{name}</h3>" + _table(["Player", "Role", *head], [[who(p), p["role_label"], *cells(p["key"])] for p in people],
                                               (0, 1, 2, 3, 4, 5)))
    if any(name == "Damage" for name, _ in groups):
        out.append("<p><small>Casts stopped includes the ones where a stun or interrupt landed in the middle of a cast, which the log "
                   "does not confirm.</small></p>")

    out.append("<h2>Player notes</h2>")
    for name, people in groups:
        out.append(f"<h3>{name}</h3><div class=notes>")
        for p in people:
            s = sections[p["key"]]
            out.append(f"<div><h4>{esc(p['name'])} <small>{esc(p['role_label'])}</small></h4><p>{esc(s['opening'])}</p>" + "".join(
                f"<p><b>{esc(_stop(i['title']))}</b> {esc(i['text'])}</p>" for i in s["change"]) + "</div>")
        out.append("</div>")

    out.append("<h2>Before the next raid</h2>")
    for name, people in groups:
        out.append(f"<h3>{name}</h3><div class=notes><ul class=todo>" + "".join(
            f"<li><b>{esc(p['name'])}:</b> {esc(i['todo'])}</li>" for p in people for i in sections[p["key"]]["change"]) + "</ul></div>")
    return out + [_footer(facts)]


def _measure(label):
    text = label.split(": ", 1)[-1]
    return f"Measured: {text}" if text else ""


def _stop(text): return text if text[-1:] in ".?:" else text + "."


def find_browser(configured=""):
    if configured:
        return configured if os.path.isfile(configured) else None
    if sys.platform == "win32":
        roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            for root in filter(None, roots):
                if os.path.isfile(os.path.join(root, tail)):
                    return os.path.join(root, tail)
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def pdf(html_file, pdf_file, configured=""):
    browser = find_browser(configured)
    if not browser:
        raise RenderError("Microsoft Edge was not found, so the PDF could not be made")
    folder = os.path.dirname(os.path.abspath(pdf_file))
    if os.path.exists(pdf_file):
        os.remove(pdf_file)
    # Its own profile, so an Edge window that is already open does not swallow the command.
    profile = tempfile.mkdtemp(prefix="browser-", dir=folder)
    try:
        process.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                     "--disable-extensions", f"--user-data-dir={profile}", "--no-pdf-header-footer",
                     f"--print-to-pdf={os.path.abspath(pdf_file)}", pathlib.Path(html_file).absolute().as_uri()],
                    TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RenderError("the browser took too long to make the PDF") from None
    except OSError as e:
        raise RenderError(f"the browser could not be started ({type(e).__name__})") from None
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    try:
        with open(pdf_file, "rb") as f:
            ok = f.read(5) == b"%PDF-"
    except OSError:
        ok = False
    if not ok:
        raise RenderError("the browser did not make a PDF")
