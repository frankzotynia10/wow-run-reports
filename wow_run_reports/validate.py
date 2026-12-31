"""Checks what the writer returned. Nothing is published unless check() finds no errors.

The writer never types a number: it uses {{fact.id}} and {{rule.<rule id>.<value>}}, which fill() replaces.
Two endings change the form: "3 minutes" becomes "3" with :n and "3-minute" with :adj.
"""
import re
import unicodedata

from . import classes, facts as numbers

PLACEHOLDER = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
NUMBER_WORD = re.compile(
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|"
    r"twent(?:y|ies)|thirt(?:y|ies)|fort(?:y|ies)|fift(?:y|ies)|sixt(?:y|ies)|sevent(?:y|ies)|eight(?:y|ies)|"
    r"ninet(?:y|ies)|hundreds?|thousands?|[mb]illions?|dozens?|half|halves|halved|halving|twice|thrice|"
    r"doubl(?:e|es|ed|ing)|tripl(?:e|es|ed|ing)|quadrupl(?:e|es|ed|ing)|quarters?|second|thirds?|fourths?|"
    r"fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?|both|couple|pair|pairs|trio|quartet|majority|zero|zeroes|"
    r"\w+fold)\b", re.I)
# "One" is fine as a word ("one of us", "one caster"), but not as a count of something the log counts.
ONE = re.compile(
    r"\b(?:one|(?:a|the|just|only) (?:single|sole|lone)|single)\s+(?:(?!(?:of|at|in|on|per|and|to|that|who|is|was)\b)"
    r"[\w\x01\x02'’-]+\s+){0,2}(?:wipe|death|kill|cast|attempt|minute|second|hour|interrupt|stop|swing|hit|use|removal|boss)\b|"
    r"\bone time\b|\b(?:died|dies|wiped|used|cast|happened|pressed|only|just)\s+once\b"
    r"(?=\s*(?:[.,;:?]|$|(?:in|on|during|at|all|this)\b))", re.I)
PRONOUN = re.compile(r"\b(?:he|him|his|himself|she|her|hers|herself|you|your|yours|yourself)\b", re.I)
# Words that describe how a spell works rather than what happened in the log.
MECHANIC = re.compile(
    r"\b(?:taunts?|taunting|stack(?:s|ing)?|lasts|costs|reduc(?:es|ing)|increas(?:es|ing)|generates?|restores?|scales?|"
    r"procs?|absorbs?|ignores?|overrides?|overwrites?|lowers|shares? a cooldown|does (?:the same|nothing)|"
    r"can(?:not|'t|’t)? be (?:interrupted|dispelled|parried|dodged)|is immune|are immune|(?:has|have) a cooldown|"
    r"cooldown (?:is|of))\b", re.I)
# The same, for a spell name in front: "Swipe hits ...". The past tense tells what happened, the present how it works.
WORKS = (r"\s+(?:(?:also|always|never|only|usually|still|then)\s+)?(?:heals|hits|makes|stuns|stops|slows|turns|deals|gives|lets|"
         r"raises|removes|breaks|blocks|forces|interrupts|prevents|works|affects|hurts|protects|does|is a|cannot|can)\b")
HEDGE = re.compile(r"^\W*(?:check|ask|test|find out|talk)\b|\b(?:may|might|could|perhaps|maybe|whether|if|unsure|unknown|not sure|not confirmed|unconfirmed|"
                   r"(?:do not|don['’]t|does not|cannot) (?:know|show|tell|say))\b", re.I)
WORD = re.compile(r"[^\W\d_][\w'’-]*")
COMMON = set("""a an the this that these those it its they their there here everyone everybody nobody someone each every most
some all none any healing damage threat mana rage energy focus health death deaths dying cast casts pull pulls swing swings
time group tank healer hunter trash boss bosses enemy enemies pet pets nothing something anything what which who when where
why how cooldowns interrupts potions overhealing uptime debuffs buffs melee attempt attempts one once wipe wipes fight
fights run i we you if and but or so on in at for from with without after before during while still also only no not
discord mayfair labs i'd i'll i've aoe dps hp is was had has did does do can could would should will may might""".split())
NAME_VERB = re.compile(r"^(?:['’]s\b|\s+(?:is|was|had|has|did|does|kept|keeps|held|used|cast|took|went|got|can|could|"
                       r"should|dealt|hit|ran|led|made|gave|put|let|stood|\w{2,}ed)\b|\s+and [A-Z\x01\x02])")
BASES = ("log", "rule", "question")

UNITS = re.compile(r"(%|\b(?:casts?|seconds?|minutes?|times?|wipes?|deaths?|attempts?|swings?|attacks?|bosses|boss|rage|mana|hours?))"
                   r"\s*(?:%|percent\b|\1\b)", re.I)


def _mentions(text, rule):
    text = text.lower().replace("’", "'")
    return any(s.lower() in text for s in rule["spells"])


def vocabulary(facts, rules):
    """(names from the log and rules, every single word in them)."""
    names = set(facts["names"]) | {p["name"] for p in facts["players"]} | {facts["dungeon"]}
    texts = [p["role_label"] for p in facts["players"]] + [p["class"] for p in facts["players"]]
    for rs in rules.values():
        for r in rs:
            names.update(r["spells"])
            texts.append(r["text"])
    if facts.get("raid"):
        texts.append("raid raiders")
    words = {w.lower().replace("’", "'") for t in list(names) + texts for w in WORD.findall(t)}
    names = {n for n in names if len(re.findall(r"[^\W\d_]", n)) > 2 and not (NUMBER_WORD.fullmatch(n))}
    return sorted(names, key=len, reverse=True), words


def _known(word, words):
    w = word.lower().replace("’", "'")
    forms = [w, re.sub(r"'s?$", "", w)]
    forms += [re.sub(end, "", f) for f in forms for end in ("s$", "es$", "ed$", "d$", "ing$", "led$", "ling$")]
    forms += [f + "e" for f in forms if f != w]
    return any(f in words or f in COMMON for f in forms) or ("-" in w and all(_known(p, words) for p in w.split("-") if p))


ONE_MANY = re.compile(r"(?<![\d.,])1 (?:casts|seconds|minutes|hours|times|wipes|deaths|attempts|attacks|effects|swings|bosses|"
                      r"people|enemies)\b|(?<![\d.,])(?!1 )\d[\d,]* (?:cast|second|minute|hour|time|wipe|death|attempt|attack|"
                      r"effect|swing|boss|person)\b")
ARTICLE = re.compile(r"\b(?:a|an)\s+[\d,.]+ (?:minutes|seconds|hours)\s+\w", re.I)
FORMS = ("", "n", "adj")


def form(text, how):
    """"3 minutes" as it is, as "3", or as "3-minute". None if the text has no such form."""
    m = re.fullmatch(r"((?:about )?\d[\d,.]*%?)(?: ([a-z]+))?", text)
    if how == "n":
        return m[1] if m else None
    if how == "adj":
        one = {"people": "person", "bosses": "boss", "enemies": "enemy"}
        return f"{m[1]}-{one.get(m[2], m[2].removesuffix('s'))}" if m and m[2] else None
    return text


def shown(fact):
    """How a fact reads in a sentence: "no casts" instead of "0 casts", and "once" instead of "1 time"."""
    if fact["text"] == "1 time":
        return "once"
    return "no " + fact["text"][2:] if fact["kind"] == "count" and fact["text"].startswith("0 ") and fact["text"] != "0 times" \
        else fact["text"]


class Checker:
    def __init__(self, facts, rules, previous_facts=None):
        """rules: {player key: [rules for that player's spec]}"""
        self.facts = {**facts["facts"], **(previous_facts or {})}
        self.data, self.rules = facts, rules
        self.has_previous = bool(previous_facts)
        self.names, self.words = vocabulary(facts, rules)
        people = {p["name"] for p in facts["players"]}
        exact = lambda n: r"(?<!\w)" + re.escape(n).replace("'", "['’]") + r"(?!\w)"
        self.masks = [(re.compile(exact(n)), "\x02" if n in people else "\x01") for n in self.names]
        spells = [exact(n) for n in self.names if n not in people and n != facts["dungeon"]]
        self.works = re.compile("(" + "|".join(spells or ["(?!)"]) + ")" + WORKS)
        self.errors = []

    # one piece of text

    def text(self, value, where, basis="log", rules=(), limit=700, empty=False):
        if not isinstance(value, str):
            self.errors.append(f"{where}: must be text")
            return
        if not value.strip():
            if not empty:
                self.errors.append(f"{where}: is empty")
            return
        err = lambda m: self.errors.append(f"{where}: {m}")
        for whole in PLACEHOLDER.findall(value):
            id, _, how = whole.partition(":")
            if how not in FORMS:
                err(f"unknown placeholder {{{{{whole}}}}}; the only endings are :n and :adj")
                continue
            if id.startswith("rule."):
                rule_id, _, name = id[5:].partition(".")
                rule = next((r for r in rules if r["id"] == rule_id), None)
                if not rule:
                    err(f"{{{{{id}}}}} needs {rule_id} in this item's rules list")
                elif name not in rule["values"]:
                    err(f"unknown placeholder {{{{{id}}}}}")
                elif form(rule["values"][name], how) is None:
                    err(f"{{{{{whole}}}}}: '{rule['values'][name]}' has no :{how} form")
            elif id not in self.facts:
                err(f"unknown placeholder {{{{{id}}}}}")
            elif form(self.facts[id]["text"], how) is None:
                err(f"{{{{{whole}}}}}: '{self.facts[id]['text']}' has no :{how} form")
        plain = PLACEHOLDER.sub("\x00", value)
        if "{" in plain or "}" in plain:
            err("broken placeholder; write {{fact.id}}")
        masked = plain
        for m, mark in self.masks:
            masked = m.sub(mark, masked)
        digits = {c for c in masked if c.isnumeric() or unicodedata.category(c).startswith("N")}
        if digits:
            err(f"contains the digit {sorted(digits)[0]}; use a placeholder")
        for w in sorted({m.group(0).lower() for m in NUMBER_WORD.finditer(masked)}):
            err(f"contains the number word '{w}'; use a placeholder or leave it out")
        m = ONE.search(masked)
        if m:
            err(f"counts with '{re.sub('[^ -~]', '...', m.group(0))}'; use a placeholder or leave it out")
        for w in sorted({m.group(0).lower() for m in PRONOUN.finditer(plain)}):
            err(f"contains '{w}'; use the name or 'they'")
        if "!" in plain:
            err("contains an exclamation mark")
        if "—" in plain or "–" in plain:
            err("contains a dash used as punctuation; use a comma or a new sentence")
        if re.search(r"[<>@\n]|https?:|www\.", plain) or any(unicodedata.category(c) in ("So", "Cs", "Co", "Cc", "Cf")
                                                          for c in plain if c != "\x00"):
            err("contains a symbol, line break, emoji or address that is not allowed")
        self._mechanics(value, basis, rules, err)
        self._names(masked, err)
        result = self.fill(value)
        if len(result) > limit:
            err(f"is too long ({len(result)} characters, the limit is {limit})")
        m = UNITS.search(result)
        if m:
            err(f"repeats a unit ('{m.group(0)}'); the placeholder already includes it")
        m = ONE_MANY.search(result)
        if m:
            err(f"reads as '{m.group(0)}'; use the placeholder without :n")
        m = ARTICLE.search(result)
        if m:
            err(f"reads as '{m.group(0)}...'; use :adj, which gives '3-minute'")

    def _mechanics(self, value, basis, rules, err):
        """How something works needs a rule that is about it, or has to be a question."""
        for sentence in re.split(r"(?<=[.?:;])\s+", PLACEHOLDER.sub("\x00", value)):
            found = self.works.search(sentence)
            masked = sentence
            for m, mark in self.masks:
                masked = m.sub(mark, masked)
            word = MECHANIC.search(masked)
            what = (found or word) and (found or word).group(0)
            if not what:
                continue
            if basis == "log":
                err(f"'{what}' explains how something works; cite a confirmed rule (basis rule) or ask it as a question")
            elif basis == "question":
                if not sentence.rstrip().endswith("?") and not HEDGE.search(sentence) and \
                        not any(r["status"] == "confirmed" for r in rules):
                    err(f"'{what}' is stated as a fact without a confirmed rule; make it part of the question")
            elif found and not any(_mentions(found.group(1), r) for r in rules):
                err(f"'{what}' explains how {found.group(1)} works, but no rule in this item is about it")

    def _names(self, masked, err):
        for m in WORD.finditer(masked):
            word = m.group(0)
            if not word[0].isupper() or _known(word, self.words):
                continue
            before = masked[:m.start()].rstrip(" \"“‘'(")
            starts = not before or before[-1] in ".?:;"
            if not starts or NAME_VERB.match(masked[m.end():]) or re.search(r"['’]s$", word):
                err(f"'{word}' is not a player, spell or creature in this run; if it is an ordinary word, reword the sentence")

    def fill(self, value):
        """Replace placeholders. Only call this on text that passed the checks."""
        def one(m):
            id, _, how = m.group(1).partition(":")
            if id.startswith("rule."):
                rule_id, _, name = id[5:].partition(".")
                return form(next((r["values"].get(name, "") for rs in self.rules.values() for r in rs if r["id"] == rule_id), ""),
                            how) or ""
            fact = self.facts.get(id)
            return (form(fact["text"], how) or "" if how else shown(fact)) if fact else ""
        return PLACEHOLDER.sub(one, value)

    # the whole report

    def _item(self, item, where, allowed, fields):
        if not isinstance(item, dict):
            self.errors.append(f"{where}: must be an object")
            return
        basis, cited = item.get("basis"), item.get("rules")
        if basis not in BASES:
            self.errors.append(f"{where}: basis must be log, rule or question")
            return
        if not isinstance(cited, list) or not all(isinstance(c, str) for c in cited):
            self.errors.append(f"{where}: rules must be a list of rule ids")
            return
        rules = [r for r in allowed if r["id"] in cited]
        for c in set(cited) - {r["id"] for r in rules}:
            self.errors.append(f"{where}: rule '{c}' is not in this player's rules")
        loose = [r["id"] for r in rules if r["status"] != "confirmed"]
        if basis == "rule":
            if not cited:
                self.errors.append(f"{where}: basis rule needs at least one rule id")
            if loose:
                self.errors.append(f"{where}: rule '{loose[0]}' is unconfirmed, so this must be a question")
            # A rule cannot back up a claim about something else.
            words = " ".join(str(item.get(f, "")) for f, _ in fields)
            for r in rules:
                if r["spells"] and f"{{{{rule.{r['id']}." not in words and not _mentions(words, r):
                    self.errors.append(f"{where}: cites '{r['id']}' but does not mention {numbers.join(r['spells'])}")
        if basis == "log" and cited:
            self.errors.append(f"{where}: basis log cannot cite rules; use basis rule or question")
        for f, limit in fields:
            self.text(item.get(f), f"{where}.{f}", basis, rules, limit)
        asks = "?" in str(item.get("text", ""))
        if basis == "question" and not asks:
            self.errors.append(f"{where}: basis question must be worded as a question with a question mark")
        if basis != "question" and asks:
            self.errors.append(f"{where}: has a question mark but its basis is not question")
        if basis == "question" and "todo" in item and not re.match(r"(?:Check|Ask|Test|Find out|Talk)\b", str(item["todo"])):
            self.errors.append(f"{where}.todo: for a question, start with Check, Ask, Test, Talk or Find out")
        if basis == "log" and not PLACEHOLDER.search(" ".join(str(item.get(f, "")) for f, _ in fields)):
            self.errors.append(f"{where}: basis log needs at least one fact placeholder")

    def _list(self, value, where, low, high):
        if not isinstance(value, list) or not low <= len(value) <= high:
            self.errors.append(f"{where}: needs {low} to {high} entries")
            return []
        return value

    def check(self, report):
        self.errors = []
        if not isinstance(report, dict):
            return ["the answer is not a JSON object"]
        raid = self.data.get("raid")
        self.text(report.get("summary"), "summary", limit=1200 if raid else 900)
        self.text(report.get("since_last_time", ""), "since_last_time", limit=700, empty=not self.has_previous)
        if not self.has_previous and report.get("since_last_time"):
            self.errors.append("since_last_time: must be empty, there is no previous run")

        keys = [p["key"] for p in self.data["players"]]
        got = report.get("players") if isinstance(report.get("players"), list) else []
        got = [p for p in got if isinstance(p, dict)]
        seen = [p.get("player") for p in got]
        for k in keys:
            if seen.count(k) != 1:
                self.errors.append(f"players: needs exactly one section for '{k}'")
        for k in seen:
            if k not in keys:
                self.errors.append(f"players: '{k}' is not in this group")
        for p in got:
            k = p.get("player")
            if k not in keys:
                continue
            allowed = self.rules.get(k, [])
            self.text(p.get("opening"), f"{k}.opening", limit=400)
            for i, item in enumerate(self._list(p.get("working"), f"{k}.working", *((0, 0) if raid else (2, 6))), 1):
                self._item(item, f"{k}.working[{i}]", allowed, [("text", 350)])
            for i, item in enumerate(self._list(p.get("change"), f"{k}.change", 1, 1 if raid else 4), 1):
                where = f"{k}.change[{i}]"
                self._item(item, where, allowed, [("title", 90), ("text", 550), ("todo", 90)])
                if isinstance(item, dict):
                    metric = item.get("metric")
                    if metric != "" and (not isinstance(metric, str) or self.data["facts"].get(metric, {}).get("num") is None):
                        self.errors.append(f"{where}.metric: must be the id of a numeric fact from this run, or empty")
                    if item.get("goal") not in ("lower", "higher"):
                        self.errors.append(f"{where}.goal: must be lower or higher")
                    elif isinstance(metric, str):
                        better = self._better_metric(metric, item["goal"])
                        if better:
                            self.errors.append(f"{where}.metric: {metric} does not show whether this worked; use {better}")

        wiped = [b["key"] for b in self.data["bosses"] if b["wiped"]]
        got = report.get("bosses") if isinstance(report.get("bosses"), list) else []
        got = [b for b in got if isinstance(b, dict)]
        if sorted(str(b.get("boss")) for b in got) != sorted(wiped):
            self.errors.append(f"bosses: needs exactly one section for each of {wiped or 'no bosses'}")
        everyone = [r for rs in self.rules.values() for r in rs]
        for b in got:
            if b.get("boss") in wiped:
                self.text(b.get("opening"), f"{b['boss']}.opening", limit=500)
                self.text(b.get("after"), f"{b['boss']}.after", limit=600)
                for i, item in enumerate(self._list(b.get("plan"), f"{b['boss']}.plan", 1, 5), 1):
                    self._item(item, f"{b['boss']}.plan[{i}]", everyone, [("text", 300)])
        return self.errors

    def _better_metric(self, metric, goal):
        """Buffs are judged by the time they were up, interrupts by whether something was being cast."""
        m = re.fullmatch(r"([^.]+)\.casts\.([^.]+)", metric)
        if not m:
            return ""
        who, spell = m[1], m[2].removesuffix("-bear")
        if f"{who}.{spell}.on_cast" in self.facts:
            return f"{who}.{spell}." + ("on_cast" if goal == "higher" else "no_cast")
        if goal == "higher" and classes.lasting(spell.replace("-", " ").replace("hunters", "hunter's")):
            return next((id for id in (f"{who}.{kind}.{spell}" for kind in ("uptime", "debuff_uptime")) if id in self.facts), "")
        return ""

    def filled(self, report):
        """The report with every placeholder replaced."""
        def walk(x):
            if isinstance(x, str):
                return self.fill(x)
            if isinstance(x, list):
                return [walk(v) for v in x]
            return {k: v if k in ("metric", "goal", "basis", "rules", "player", "boss") else walk(v)
                    for k, v in x.items()} if isinstance(x, dict) else x
        return walk(report)
