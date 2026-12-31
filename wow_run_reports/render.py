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

# Colors from the brand guide's tokens.json: door, railing, portland, mist. The boxes with numbers are white. Sizes are for print.
CSS = """
@page { size: Letter; margin: 16mm 0 17mm; background: #f4f4f4;
  @bottom-right { content: counter(page) " / " counter(pages); font: 8pt "Segoe UI", system-ui, sans-serif; color: #5d6268; padding-right: 18mm; } }
@page :first { margin-top: 0; }
* { box-sizing: border-box; }
html { background: #f4f4f4; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; padding: 0 18mm; color: #17181a; font: 10.5pt/1.5 "Segoe UI", system-ui, "Open Sans", sans-serif; }
h1, h2, .name { font-family: Bahnschrift, "DIN Alternate", "Segoe UI", sans-serif; font-weight: 600; line-height: 1.2; }
h1 { font-size: 25pt; margin: 0 0 1mm; }
h2 { font-size: 16pt; margin: 7.5mm 0 2mm; }
h3 { font-size: 10.5pt; font-weight: 600; margin: 4mm 0 1.5mm; }
h1, h2, h3 { break-after: avoid; break-inside: avoid; }
p { margin: 0 0 2.5mm; orphans: 3; widows: 3; }
ul, ol { margin: 0; padding-left: 0; list-style: none; }
li { margin: 0 0 1.8mm; padding-left: 7mm; position: relative; break-inside: avoid; }
li:first-child { break-before: avoid; }
li b { font-weight: 600; }
.lead { break-after: avoid; }
small { color: #5d6268; font-size: 8.5pt; }
.keep { break-inside: avoid; }

.top { padding: 14mm 0 0; }
.logo { display: block; height: 11mm; margin: 0 0 5mm; }
hr { border: 0; border-top: 1px solid #5d6268; margin: 0 0 6mm; }
.date { color: #5d6268; margin: 0; }
.tiles { display: flex; gap: 3mm; margin: 5mm 0 0; break-inside: avoid; }
.tiles div { flex: 1; padding: 2.5mm 3.5mm; border: 1px solid #bfc1c1; border-radius: 1.2mm; background: #fff; color: #5d6268;
  font-size: 8.5pt; line-height: 1.35; }
.tiles b { display: block; color: #17181a; font-size: 16pt; font-weight: 600; line-height: 1.25; white-space: nowrap; }
.standouts { margin: 2mm 0 0; }
.standouts b { font-size: 12.5pt; white-space: normal; }

.panel { background: #fff; border: 1px solid #bfc1c1; border-radius: 1.2mm; margin: 3mm 0 4mm; padding: 1mm 4mm;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }
.panel th { color: #5d6268; }
.panel table { margin: 0; }
.panel th, .panel td { border: 0; border-top: 1px solid #dcdddd; padding: 1.6mm 3mm 1.6mm 0; vertical-align: middle; }
.panel th { border-top: 0; font-weight: 400; font-size: 8.5pt; }
.panel td b { font-weight: 600; }
.panel td.wide { width: 36%; }
td.wide { padding-right: 4mm; }
.panel td.wide { padding-right: 7mm; }
.bar { display: flex; align-items: center; gap: 2mm; white-space: nowrap; }
.bar span { flex: 1; }
.bar > span:not(.spell) { background: #ececec; border-radius: 0 0.8mm 0.8mm 0; }
.bar span span { display: block; height: 2.6mm; min-width: 0.4mm; border-radius: 0 0.8mm 0.8mm 0; }
.bar em { font-style: normal; width: 8mm; text-align: right; }
.panel .bar em { width: 12mm; }
.role { width: 5mm; height: 5mm; vertical-align: -1.2mm; margin-right: 1.5mm; }
.mark { width: 4.2mm; height: 4.2mm; vertical-align: -0.9mm; margin-right: 1.2mm; }
.pips .mark { margin-right: 0.8mm; }

.player { display: flex; gap: 7mm; margin: 7.5mm 0 3mm; padding: 3.5mm 5mm; break-inside: avoid; break-after: avoid; }
.player > div { flex: 1; }
.player > div:first-child { flex: 1.15; }
.player h2 { margin: 0; font-size: 18pt; }
.player .role { width: 6mm; height: 6mm; vertical-align: -1mm; }
.figures { display: flex; gap: 4.5mm; white-space: nowrap; margin-top: 3mm; font-size: 8.5pt; line-height: 1.3; color: #5d6268; }
.figures b { display: block; color: #17181a; font-size: 13pt; font-weight: 600; }
.spells { font-size: 9pt; line-height: 1.3; }
.spells .bar { margin-top: 1.1mm; }
.spells .bar .spell { flex: none; width: 34mm; overflow: hidden; text-overflow: ellipsis; }
.panel .spells .bar em { width: 9mm; }

table { width: 100%; border-collapse: collapse; margin: 3mm 0 4mm; font-size: 9.5pt; line-height: 1.4; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
tr:nth-last-child(2) { break-after: avoid; }
th, td { border: 0 solid #bfc1c1; border-bottom-width: 1px; padding: 1.5mm 2.4mm 1.5mm 0; text-align: left; vertical-align: top; }
th { font-weight: 600; border-bottom-color: #5d6268; vertical-align: bottom; }
td.num { white-space: nowrap; }
.good li .mark, .number { position: absolute; left: 0; top: 0.7mm; }
.plan li::before { content: ""; position: absolute; left: 1.5mm; top: 2.1mm; width: 1.6mm; height: 1.6mm; border-radius: 1mm; background: #17181a; }
.number { width: 4.6mm; height: 4.6mm; border-radius: 3mm; background: #17181a; color: #f4f4f4; font-size: 8pt; line-height: 4.6mm;
  font-weight: 600; text-align: center; }
.todo li::before { content: ""; position: absolute; left: 0.5mm; top: 1mm; width: 3.4mm; height: 3.4mm;
  border: 1px solid #5d6268; border-radius: 0.8mm; }
.strip { border-bottom: 1px solid #bfc1c1; padding: 0 0 0.8mm 3mm; margin: 0 0 1.5mm;
  font-size: 10pt; font-weight: 600; break-after: avoid; }
.strip small { font-weight: 400; }
.lists { display: grid; grid-template-columns: 1fr 1fr; gap: 4mm 8mm; }
.lists > div { break-inside: avoid; }
footer { border-top: 1px solid #5d6268; margin-top: 8mm; padding-top: 3mm; color: #5d6268; font-size: 9pt; break-inside: avoid; }
"""

RAID_CSS = """
.panel td { padding-top: 1.25mm; padding-bottom: 1.25mm; }
.notes { columns: 2; column-gap: 8mm; font-size: 9.5pt; line-height: 1.45; }
.notes > div { break-inside: avoid; padding-bottom: 3.5mm; }
.notes p { margin: 0 0 1mm; }
.notes p b { font-weight: 600; }
.notes .todo li { margin-bottom: 2mm; }
"""

# The game's class colors, which every player knows, made dark enough to see on white. Priests are white in the game, so grey here.
CLASS_COLORS = {"druid": "#e06500", "hunter": "#6f9a35", "mage": "#1592b5", "paladin": "#dc5f97", "priest": "#858a90", "rogue": "#a89000",
                "shaman": "#0070dd", "warlock": "#7374e0", "warrior": "#a87b4a"}
# Drawn here, because not every font has these signs.
MARKS = {"yes": ("#16a34a", "#fff", "M7 12.5l3.5 3.5L17 9"), "no": ("#ad2a31", "#fff", "M8 8l8 8M16 8l-8 8"),
         "warning": ("#ffbb33", "#17181a", "M12 6.5v7M12 17v.1"), "even": ("#5d6268", "#fff", "M7.5 12h9")}
RESULTS = {"Kill": "yes", "Wipe": "no", "Not finished": "even", "Killed": "yes", "Not killed": "no",
           "Better": "yes", "Worse": "warning", "About the same": "even", "Still to do": "even"}
ROLES = {"tank": "M12 3l7.5 2.8v5.4c0 4.6-3 8-7.5 9.8-4.5-1.8-7.5-5.2-7.5-9.8V5.8z", "healer": "M9 3.5h6V9h5.5v6H15v5.5H9V15H3.5V9H9z",
         "damage": "M4 4l11.5 11.5M13 18l5-5M16 16l4 4M20 4L8.5 15.5M11 18l-5-5M8 16l-4 4"}


class Html(str):
    """Text that is already HTML. Everything else is escaped."""


class RenderError(Exception):
    """Safe to print and to post."""


def title(facts):
    return f"{re.sub(r'^The ', '', facts['dungeon'])} {'raid' if facts.get('raid') else 'run'} review, {facts['short_date']}"


def _table(head, rows, nowrap=(), wide=None):
    """A cell is text, (text, smaller text under it), or Html. wide: the column that holds the bars."""
    show = lambda c: c if isinstance(c, Html) else f"{esc(c[0])}<br><small>{esc(c[1])}</small>" if isinstance(c, tuple) else esc(str(c))
    kind = lambda tag, i: "" if tag == "th" else " class=wide" if i == wide else " class=num" if i in nowrap else ""
    cells = lambda tag, row: "".join(f"<{tag}{kind(tag, i)}>{show(c)}</{tag}>" for i, c in enumerate(row))
    body = "".join(f"<tr>{cells('td', r)}</tr>" for r in rows)
    whole = " class=keep" if len(rows) <= 6 else ""    # short tables stay on one page
    return f"<table{whole}><thead><tr>{cells('th', head)}</tr></thead><tbody>{body}</tbody></table>"


def _panel(*table, **more): return f"<div class=panel>{_table(*table, **more)}</div>"


def _color(p): return CLASS_COLORS.get(p["class"], "#5d6268")


def _icon(p):
    return (f'<svg class="role" viewBox="0 0 24 24" fill="none" stroke="{_color(p)}" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round"><path d="{ROLES.get(p["role"], ROLES["damage"])}"/></svg>')


def _mark(name):
    fill, ink, path = MARKS[name]
    return (f'<svg class="mark" viewBox="0 0 24 24"><circle cx="12" cy="12" r="12" fill="{fill}"/><path d="{path}" fill="none" '
            f'stroke="{ink}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _result(text):
    """A mark and the word, never only a color."""
    return Html((_mark(RESULTS[text]) if text in RESULTS else "") + esc(text))


def _bar(num, most, color, text, name=""):
    label = f"<span class=spell>{esc(name)}</span>" if name else ""
    width = min(max(num / most, 0), 1) * 100 if most else 0
    return Html(f'<div class=bar>{label}<span><span style="width:{width:.1f}%;background:{color}"></span></span><em>{esc(text)}</em></div>')


def _who(p, under=""):
    pet = " <small>(+ pet)</small>" if p["pet"] else ""
    return Html(f"{_icon(p)}<b>{esc(p['name'])}</b>{pet} <small>{esc(p['role_label'])}{'<br>' + esc(under) if under else ''}</small>")


def _strip(p, tag="h3"):
    return f'<{tag} class=strip style="border-left:1.2mm solid {_color(p)}">{esc(p["name"])} <small>{esc(p["role_label"])}</small></{tag}>'


def _num(facts, *ids): return sum(facts["facts"][id]["num"] or 0 for id in ids if id in facts["facts"])


def _text(facts, id): return facts["facts"][id]["text"] if id in facts["facts"] else ""


def _standouts(facts):
    """Who did the most of something. Only good things, and nothing when it is a tie."""
    best = []
    for what, ids, show in (("most damage", ("share",), "share"), ("most damage on bosses", ("boss_share",), "boss_share"),
                            ("most healing", ("healing_share",), "healing_share"),
                            ("most casts stopped*", ("stops_confirmed", "stops_inferred"), None),
                            ("most harmful effects removed", ("dispels",), None)):
        score = sorted(((_num(facts, *(f"{p['key']}.{id}" for id in ids)), i) for i, p in enumerate(facts["players"])), reverse=True)
        if not score or not score[0][0] or len(score) > 1 and score[1][0] == score[0][0]:
            continue
        p = facts["players"][score[0][1]]
        if what == "most damage on bosses" and best and best[0][0] is p:
            continue    # says the same thing twice
        best.append((p, what, _text(facts, f"{p['key']}.{show}") if show else f"{score[0][0]:,}"))
    stops = any(_num(facts, f"{p['key']}.stops_confirmed", f"{p['key']}.stops_inferred") for p in facts["players"])
    note = STOPS if stops else ""    # the star is on the players' own panels as well
    if not best:
        return note
    tiles = "".join(f"<div><b>{_icon(p)}{esc(p['name'])}</b>{esc(n)} · {what}</div>" for p, what, n in best[:4])
    return f'<div class=keep><h3>Standouts</h3><div class="tiles standouts">{tiles}</div>{note}</div>'


STOPS = ("<p class=lead style='margin-top:1.5mm'><small>* Includes the ones where a stun or interrupt landed in the middle of a cast, which the log "
         "does not confirm.</small></p>")


def _source(facts):
    where = "raid" if facts.get("raid") else "dungeon"
    return f" · From {esc(facts['recorder'])}’s combat log, counting only time inside the {where}" if facts["recorder"] else ""


def _pips(b): return Html("<span class=pips>" + "".join(_mark(RESULTS.get(a["result"], "even")) for a in b["attempts"]) + "</span>")


def _player(facts, p):
    """The panel above a player's page: a few numbers for the role, and the abilities that did the most."""
    k = p["key"]
    text = lambda id: _text(facts, f"{k}.{id}")
    figures = {"tank": [("melee_share", "of enemy swings"), ("share", "of the damage")],
               "healer": [("healing", "healing"), ("overheal", "overhealing")]}.get(
        p["role"], [("share", "of the damage"), ("boss_share", "on bosses")])
    figures = [(text(id), what) for id, what in figures if text(id)]
    stops, deaths = _num(facts, f"{k}.stops_confirmed", f"{k}.stops_inferred"), _num(facts, f"{k}.deaths")
    if stops:
        figures.append((f"{stops:,}", "casts stopped*"))
    figures.append((f"{deaths:,}", "death" if deaths == 1 else "deaths"))
    kind, title = ("heal_share.", "Healing by spell") if p["role"] == "healer" else ("damage_share.", "Damage by ability")
    # The labels read "Fenna: Auto Shot as part of Fenna's damage".
    spells = [(f["label"].split(": ", 1)[-1].rsplit(" as part of ", 1)[0], f) for id, f in facts["facts"].items()
              if id.startswith(f"{k}.{kind}") and f["num"]]
    spells = sorted(spells, key=lambda x: -x[1]["num"])[:5]
    most = spells[0][1]["num"] if spells else 0
    bars = f"<div class=spells><small>{title}</small>" + "".join(
        _bar(f["num"], most, _color(p), f["text"], spell) for spell, f in spells) + "</div>" if spells else ""
    return (f'<div class="panel player" style="border-left:2mm solid {_color(p)}"><div><h2>{_icon(p)}{esc(p["name"])}</h2>'
            f'<small>{esc(p["role_label"])}</small><div class=figures>' +
            "".join(f"<div><b>{esc(n)}</b>{esc(what)}</div>" for n, what in figures) + f"</div></div>{bars}</div>")


def html(facts, report, comparison=None, trend=None):
    """Everything that comes from the log or the writer goes through esc(). trend: see trends.table()."""
    if facts.get("raid"):
        return _page(facts, _raid(facts, report, comparison, trend), CSS + RAID_CSS)
    f = facts["facts"]
    sections = {p["player"]: p for p in report["players"]}
    # Tank, healer, then damage, most damage first.
    order = sorted(facts["players"], key=lambda p: {"tank": 0, "healer": 1}.get(p["role"], 2))
    names = {p["key"]: p["name"] for p in facts["players"]}
    out = [_top(facts), "<h2>Summary</h2>", f"<p>{esc(report['summary'])}</p>", _standouts(facts)]
    share = lambda p: f[f"{p['key']}.share"]["num"]
    most = max((share(p) for p in facts["players"] if p["role"] != "healer"), default=0)
    out.append("<div class=keep><h2>The group</h2>" + _panel(
        ["Player, and the biggest fix", "Share of damage", "On bosses"],
        [[_who(p, sections[p["key"]]["change"][0]["todo"]),
          p["share"] if p["role"] == "healer" else _bar(share(p), most, _color(p), p["share"]), p["boss_share"]]
         for p in facts["players"]], (2,), wide=1) + "</div>")
    if facts["bosses"]:
        out.append("<div class=keep><h2>Bosses</h2>" + _table(
            ["Boss", "Attempts", "Result", "Length of the kill"],
            [[b["name"], _pips(b), _result("Killed" if b["killed"] else "Not killed"),
              next((a["length"] for a in b["attempts"] if a["result"] == "Kill"), "")] for b in facts["bosses"]], (2, 3)) + "</div>")

    if comparison:
        out += _since(facts, report, comparison, comparison["fixes"])
    out += _trend(trend, "dungeon")

    for p in order:
        s = sections[p["key"]]
        out.append(_player(facts, p) + f"<p class=lead>{esc(s['opening'])}</p>")
        out.append("<h3>What’s working</h3><ul class=good>" + "".join(
            f"<li>{_mark('yes')}{esc(i['text'])}</li>" for i in s["working"]) + "</ul>")
        out.append("<h3>What to change</h3><ol>" + "".join(
            f"<li><span class=number>{n}</span><b>{esc(_stop(i['title']))}</b> {esc(i['text'])}</li>" for n, i in enumerate(s["change"], 1)) + "</ol>")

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
                   _table(head, [[_result(a["result"]) if k == "result" else a.get(k, "") for k in keys] for a in b["attempts"]],
                          (0, 1, 2)) + "</div>")
        out.append(_plan(s))

    lists = "".join(f"<div>{_strip(p)}<ul class=todo>" + "".join(
        f"<li>{esc(i['todo'])}</li>" for i in sections[p["key"]]["change"]) + "</ul></div>" for p in order)
    out.append(f"<div class=keep><h2>Before the next run</h2><div class=lists>{lists}</div>{_footer(facts)}</div>")
    return _page(facts, out)


def _plan(s):
    return f"<p>{esc(s['after'])}</p><h3>Plan for next time</h3><ul class=plan>" + "".join(
        f"<li>{esc(i['text'])}</li>" for i in s["plan"]) + "</ul>"


def _since(facts, report, comparison, fixes):
    out = ["<h2>Since last time</h2>", f"<p>{esc(report['since_last_time'])}</p>",
           _table(["", comparison["date"], facts["short_date"]], comparison["rows"], (1, 2))]
    if comparison["fixes"]:
        out.append("<h3>Fixes from last time</h3>")
    if fixes:
        out.append(_table(["Player", "Fix", comparison["date"], facts["short_date"], "Result"],
                          [[x["player"], (x["fix"], _measure(x["label"])), x["last"], x["now"], _result(x["result"])] for x in fixes], (0, 4)))
    return out


def _trend(trend, place):
    if not trend or not trend["rows"]:
        return []
    return [f"<div class=keep><h2>Your last {len(trend['dates'])} runs of this {place}</h2>" +
            _table(["", *trend["dates"]], trend["rows"], tuple(range(1, len(trend["dates"]) + 1))) + "</div>"]


def _top(facts):
    """The top of the first page: the logo, a rule, the title and the main numbers."""
    with open(os.path.join(BRAND, "logo-on-light.svg"), encoding="utf-8") as f:
        logo = f.read().replace("<svg ", '<svg class="logo" ', 1)
    minutes = _text(facts, "run.minutes").replace(" minutes", " min").replace(" minute", " min")
    many = lambda id, one, more: (f"{_num(facts, id):,}", one if _num(facts, id) == 1 else more)
    stats = [(minutes, "inside"), (f"{_num(facts, 'run.bosses_killed')} of {_num(facts, 'run.bosses_pulled')}", "bosses killed"),
             many("run.wipes", "wipe", "wipes"), many("run.deaths", "death", "deaths"), many("run.players", "player", "players")]
    tiles = "".join(f"<div><b>{esc(n)}</b>{what}</div>" for n, what in stats)
    return (f"<div class=top>{logo}<hr><h1>{esc(title(facts))}</h1><p class=date>{esc(facts['date'])}{_source(facts)}</p>"
            f"<div class=tiles>{tiles}</div></div>")


def _footer(facts):
    source = f"{esc(facts['recorder'])}’s combat log" if facts["recorder"] else "the combat log"
    return f"<footer>Mayfair Labs · Prepared from {source} of {esc(facts['date'])}.</footer>"


def _page(facts, out, css=CSS):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{esc(title(facts))}</title>'
            f"<style>{css}</style></head><body>{''.join(out)}</body></html>")


GROUPS = (("tank", "Tanks"), ("healer", "Healers"), ("damage", "Damage"))


def _raid(facts, report, comparison, trend=None):
    """The raid and its bosses first, then a table for each role and a short note for each player."""
    f = facts["facts"]
    text = lambda id: _text(facts, id)
    num = lambda *ids: f"{_num(facts, *ids):,}"
    sections = {p["player"]: p for p in report["players"]}
    groups = [(name, [p for p in facts["players"] if p["role"] == role]) for role, name in GROUPS]
    groups = [(name, people) for name, people in groups if people]

    out = [_top(facts), "<h2>Summary</h2>", f"<p>{esc(report['summary'])}</p>", _standouts(facts)]
    out.append("<h2>Bosses</h2>")
    out.append(_table(["Boss", "Attempts", "Result", "Length of the kill", "Deaths, all attempts"],
                      [[b["name"], _pips(b), Html(_mark("no") + esc(f"Best wipe at {b['best']}")) if b["best"] else
                        _result("Killed" if b["killed"] else "Not killed"), b["kill_length"], str(b["deaths"])]
                       for b in facts["bosses"]], (2, 3, 4)))

    if comparison:
        changed = [x for x in comparison["fixes"] if x["result"] != "About the same"]
        out += _since(facts, report, comparison, changed)
        same = [x["player"] for x in comparison["fixes"] if x not in changed]
        if same:
            out.append(f"<p>About the same as last time: {esc(', '.join(same))}.</p>")
    out += _trend(trend, "raid")

    written = {b["boss"]: b for b in report["bosses"]}
    for b in facts["bosses"]:
        if b["key"] not in written:
            continue
        s = written[b["key"]]
        keep = "keep" if len(b["attempts"]) <= 6 else ""
        rows = []
        for i, a in enumerate(b["attempts"], 1):
            left = f.get(f"boss.{b['key']}.{i}.boss_health")
            health = _bar(left["num"], 1, "#5d6268", left["text"]) if left else a.get("health", "")
            rows.append([a["label"], _result(a["result"]), a["length"], health, *(a.get(k, "") for k in ("deaths", "first", "killed_by"))])
        out.append(f"<div class='{keep}'><h2>{esc(b['name'])}</h2><p>{esc(s['opening'])}</p>" +
                   _table(["Attempt", "Result", "Length", "Boss health left", "Deaths", "First to die", "Most common last hits"],
                          rows, (0, 1, 2), wide=3) + "</div>")
        out.append(_plan(s))

    # For each role: the fact with the bar, its heading, the other headings, and how to fill those.
    columns = {
        "Tanks": ("melee_share", "Enemy swings faced", ["Damage taken", "Share of damage", "Deaths"],
                  lambda k: [text(f"{k}.taken"), text(f"{k}.share"), num(f"{k}.deaths")]),
        "Healers": ("healing_share", "Share of healing", ["Overhealing", "Effects removed", "Deaths"],
                    lambda k: [text(f"{k}.overheal"), num(f"{k}.dispels"), num(f"{k}.deaths")]),
        "Damage": ("share", "Share of damage", ["On bosses", "Casts stopped*", "Deaths"],
                   lambda k: [text(f"{k}.boss_share"), num(f"{k}.stops_confirmed", f"{k}.stops_inferred"), num(f"{k}.deaths")])}
    out.append("<h2>The raid</h2>")
    for name, people in groups:
        id, first, head, cells = columns[name]
        value = lambda p: _num(facts, f"{p['key']}.{id}")
        people.sort(key=lambda p: -value(p))
        out.append(f"<h3>{name}</h3>{STOPS if name == 'Damage' else ''}" + _panel(["Player", first, *head], [
            [_who(p), _bar(value(p), value(people[0]), _color(p), text(f"{p['key']}.{id}")), *cells(p["key"])] for p in people],
            (0, 2, 3, 4), wide=1))

    out.append("<h2>Player notes</h2>")
    for name, people in groups:
        out.append(f"<h3>{name}</h3><div class=notes>")
        for p in people:
            s = sections[p["key"]]
            out.append(f"<div>{_strip(p, 'h4')}<p>{esc(s['opening'])}</p>" + "".join(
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
        # A container has no sandbox for the browser to use: there WRR_BROWSER_ARGS is --no-sandbox. The page is our own file.
        process.run([browser, *os.environ.get("WRR_BROWSER_ARGS", "").split(),
                     "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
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
