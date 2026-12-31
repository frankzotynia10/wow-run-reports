"""Calculates every number in a report.

compute(run) returns a JSON-friendly dict. facts["facts"] maps a stable id to
{"text": what gets printed, "label": what it is, "num": value, "kind": count|share|seconds|amount|time|text}.
"""
import math
import re
import unicodedata
from collections import Counter, defaultdict

from . import classes, logs

DAMAGE = {"SWING_DAMAGE": 28, "SPELL_DAMAGE": 31, "RANGE_DAMAGE": 31, "SPELL_PERIODIC_DAMAGE": 31, "DAMAGE_SHIELD": 31,
          "DAMAGE_SPLIT": 31}    # event -> index of the amount. SWING_DAMAGE_LANDED repeats SWING_DAMAGE.
HEALS = ("SPELL_HEAL", "SPELL_PERIODIC_HEAL")
GROUP_FLAGS = 0x7          # me, my party, my raid
FRIENDLY = 0x10
HOSTILE = 0x40
MANA, RAGE = "0", "1"
PHYSICAL = 0x1
COMBAT_GAP = 6.0           # seconds without damage before a fight counts as over
WIPE_GAP = 60.0            # seconds between deaths that still belong to one wipe
RAID_WIPE = 0.7            # part of a raid that has to die for a wipe outside a boss fight; some always get away or left early
RAID_TANK = 0.25           # a tank in a raid faces at least this part of the melee swings the busiest tank does
RAID_HEALER = 0.2          # and a healer heals at least this part of what the best one does
KILLING_BLOW = 10.0        # seconds before a death in which the last hit counts as what killed them
DEFAULT_CAST = 3.0
LOW_MANA = 0.2
FIRST_DEATHS = 5           # names in the order of deaths of a raid
NOT_CD = classes.NOT_COOLDOWNS + ("taunt", "sunder", "rend", "judgement", "hammer of wrath", "serpent sting", "charge",
                                  "intercept", "health", "elixir", "disrupt", "will to")


def slug(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain.replace("'", "")).strip("-")


def number(n): return f"{int(round(n)):,}"
def percent(x): return f"{100 * x:.0f}%" if x >= 0.0995 or x == 0 else f"{100 * x:.1f}%"
def plural(n, one, many=None): return f"{number(n)} {one if n == 1 else many or one + 's'}"
def clock(t): return t.strftime("%I:%M %p").lstrip("0")


def minutes(seconds):
    m, s = divmod(round(seconds), 60)
    return f"{m} min {s} s" if m else f"{s} s"


def ordinal(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def overlap(a, b):
    """Seconds two merged interval lists have in common."""
    total = i = j = 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        total += max(0, hi - lo)
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return total


class Player:
    def __init__(self, guid, name, key):
        self.guid, self.name, self.key = guid, name, key
        self.cls = self.spec = ""
        self.role = "damage"
        self.damage = Counter()          # (is pet, spell) -> amount
        self.boss_damage = 0
        self.casts, self.pet_casts = Counter(), Counter()
        self.cast_times = defaultdict(list)
        self.cast_cost = Counter()       # rage
        self.taken = Counter()
        self.melee_faced = self.melee_hits = 0
        self.heal, self.over, self.heal_to = Counter(), Counter(), Counter()
        self.swings = self.capped = 0
        self.immune, self.avoided = Counter(), Counter()
        self.dispels = Counter()
        self.self_debuffs = set()        # harmful effects the log says the player put on themselves
        self.self_buffs = set()          # and good ones
        self.mana = []                   # (ts, share of maximum) at each cast
        self.deaths = []
        self.stops = Counter()           # (how, stopping spell, enemy spell)
        self.kicks = []                  # (ts, spell, target)
        self.class_id = None

    @property
    def total(self): return sum(self.damage.values())


class Group:
    """First pass: who was in the group, who owns which pet."""

    def __init__(self, run):
        names, seen, info, class_ids, owners = {}, Counter(), set(), {}, {}
        self.recorder = None
        self.spell_names = {}
        for _, _, _, e in logs.read_events(run):
            if e[0] == "COMBATANT_INFO" and len(e) > 1:
                info.add(e[1])
                m = re.match(r"(?:[^,\[]*,)*?(\d+),\[", ",".join(e)[:2000])
                if m:
                    class_ids[e[1]] = int(m[1])
                continue
            if len(e) < 9:
                continue
            for i in (1, 5):
                if e[i].startswith("Player-"):
                    try:
                        flags = int(e[i + 2], 16)
                    except ValueError:
                        continue
                    if flags & GROUP_FLAGS:
                        names[e[i]] = e[i + 1]
                        seen[e[i]] += 1
                        if flags & 1:
                            self.recorder = e[i]
                    elif e[i] in info:
                        names.setdefault(e[i], e[i + 1])
            if e[0].startswith("SPELL_") and len(e) > 10:
                self.spell_names[e[9]] = e[10]
            if e[0] in ("SPELL_SUMMON", "SPELL_CREATE") and e[1] != e[5]:
                owners[e[5]] = e[1]
            for i in (9, 12):
                if len(e) > i + 1 and e[i + 1].startswith("Player-") and e[i].startswith(("Pet-", "Creature-")):
                    owners[e[i]] = e[i + 1]
        # Someone who only passed by is never flagged as party and has no COMBATANT_INFO.
        members = [g for g in names if g in info or seen[g] >= 5]
        short = Counter(names[g].split("-")[0] for g in members)
        self.players, keys = {}, set()
        for n, g in enumerate(sorted(members, key=lambda g: names[g]), 1):
            first = names[g].split("-")[0]
            shown = first if short[first] == 1 else names[g].rsplit("-", 2)[0]
            key = slug(shown) or f"player-{n}"
            while key in keys:
                key += "-2"
            keys.add(key)
            self.players[g] = Player(g, shown, key)
            self.players[g].class_id = class_ids.get(g)
        self.owners = owners

    def find(self, guid):
        """The group member behind a guid (the player or the owner of a pet), or None."""
        for _ in range(4):
            if guid in self.players:
                return self.players[guid]
            guid = self.owners.get(guid)
            if guid is None:
                return None
        return None


class Analysis:
    """Second pass: counts everything."""

    def __init__(self, run):
        self.run = run
        self.group = Group(run)
        self.players = list(self.group.players.values())
        self.bad = [0]
        self.attempts = []
        self.enemy_starts = []           # [ts, guid, caster, spell, school, end ts, outcome]
        self.open_casts = {}
        self.cast_len = defaultdict(list)
        self.stopped = []                # (ts, player key, spell, enemy, enemy spell, "confirmed" or "inferred")
        self.stuns = []                  # (ts, target guid, player, spell, is a true interrupt)
        self.fights = []                 # moments with damage
        self.auras = {}                  # (kind, player, spell, target guid) -> start
        self.aura_times = defaultdict(list)
        self.seen_auras = set()
        self.enemy_dead = {}
        self.names = set()
        self.enemy_spells = set()
        self.enemy_melee = self.enemy_melee_hits = 0
        self.boss = None
        self.last_local = None
        self.first_local = None
        self.hits = []                   # (ts, player, amount) damage on players
        self.heals = []                  # (ts, healer, target player, effective amount)
        self.group_damage = []           # (ts, amount)
        self._feign = {}
        self._last_hit = {}              # player -> (ts, spell)
        self.killed_by = {}              # (ts of the death, player key) -> spell
        visit = None
        for v, ts, local, e in logs.read_events(run, self.bad):
            if visit is not None and v is not visit:
                self._end_visit(visit)
            if visit is not v:
                visit = v
                self.visit_start = ts
            self.first_local = self.first_local or local
            self.last_local = local
            try:
                self._event(ts, local, e)
            except (IndexError, ValueError):
                self.bad[0] += 1
        if visit is not None:
            self._end_visit(visit)
        self._finish()

    # events

    def _event(self, ts, local, e):
        k = e[0]
        if k == "ENCOUNTER_START":
            self._close_attempt(ts, None)
            self.boss = {"id": int(e[1]), "name": e[2], "t0": ts, "local": local, "hp": None}
            self.names.add(e[2])
            return
        if k == "ENCOUNTER_END":
            self._close_attempt(ts, e[5] == "1", int(e[6]) / 1000)
            return
        if k == "COMBATANT_INFO":
            p = self.group.players.get(e[1])
            for src, spell in re.findall(r"(Player-[\w-]+),(\d+),\d+", ",".join(e[30:])):
                name = self.group.spell_names.get(spell)
                if p and name:
                    self._aura_seen(("buff", p, name, p.guid))
            return
        if len(e) < 9 or k in ("SPELL_CAST_FAILED", "SWING_DAMAGE_LANDED"):
            return
        src, dst = self._member(e[1], e[3]), self._member(e[5], e[7])
        src_enemy = src is None and e[1].startswith(("Creature-", "Vehicle-")) and not int(e[3], 16) & FRIENDLY
        dst_enemy = dst is None and e[5].startswith(("Creature-", "Vehicle-")) and not int(e[7], 16) & FRIENDLY
        direct = src is not None and e[1] == src.guid
        spell = "Melee"
        if k.startswith(("SPELL_", "RANGE_", "DAMAGE_S")):
            spell = e[10]
            if src or src_enemy:
                self.names.add(spell)
            if src_enemy:
                self.enemy_spells.add(spell)
        if src_enemy:
            self.names.add(e[2])
        if dst_enemy:
            self.names.add(e[6])

        if k in DAMAGE:
            hostile = src_enemy or e[1].startswith("0000")    # effects on the ground can have no source
            self._damage(k, ts, e, spell, src, dst, hostile, dst_enemy, direct)
        elif k == "ENVIRONMENTAL_DAMAGE":
            if dst and e[5] == dst.guid:
                dst.taken[e[28]] += int(e[29])
                self._last_hit[dst] = ts, e[28]
        elif k in ("SWING_MISSED", "SPELL_MISSED", "RANGE_MISSED"):
            reason = e[9] if k == "SWING_MISSED" else e[12]
            if k == "SWING_MISSED" and src_enemy and dst:
                self.enemy_melee += 1
                if e[5] == dst.guid:
                    dst.melee_faced += 1
            if direct and dst_enemy:
                (src.immune if reason == "IMMUNE" else src.avoided)[spell if reason == "IMMUNE" else reason] += 1
        elif k == "SPELL_CAST_START":
            if src_enemy:
                self._cast_ends(e[1], ts, "stopped or replaced")
                row = [ts, e[1], e[2], spell, int(e[11], 16), None, "open"]
                self.enemy_starts.append(row)
                self.open_casts[e[1]] = row
        elif k == "SPELL_CAST_SUCCESS":
            if src_enemy:
                row = self.open_casts.get(e[1])
                if row and row[3] == spell:
                    row[5], row[6] = ts, "done"
                    self.cast_len[spell].append(ts - row[0])
                    del self.open_casts[e[1]]
            elif src:
                self._player_cast(ts, e, spell, src, direct)
        elif k in HEALS:
            amount, over = int(e[31]), int(e[33])
            if direct:
                src.heal[spell] += amount - over
                src.over[spell] += over
                if dst:
                    src.heal_to[dst.key if e[5] == dst.guid else "pet"] += amount - over
            if dst and e[5] == dst.guid:
                self.heals.append((ts, src, dst, amount - over))
        elif k == "SPELL_INTERRUPT":
            if src and dst_enemy:
                self.stuns.append((ts, e[5], src, spell, e[13], int(e[14])))
        elif k in ("SPELL_DISPEL", "SPELL_STOLEN"):
            if src:
                src.dispels[e[13]] += 1
        elif k.startswith("SPELL_AURA_"):
            self._aura(k, ts, e, spell, src, dst, dst_enemy)
        elif k == "UNIT_DIED":
            fake = len(e) > 9 and e[9] == "1"
            if dst and e[5] == dst.guid:
                if not fake and ts - self._feign.get(dst.guid, -99) > 2:
                    dst.deaths.append((ts, local))
                    at, what = self._last_hit.get(dst, (-99, ""))
                    if ts - at <= KILLING_BLOW:
                        self.killed_by[ts, dst.key] = what
            else:
                self.enemy_dead[e[5]] = ts
                self._cast_ends(e[5], ts, "died")
                for key in [a for a in self.auras if a[3] == e[5]]:
                    self._aura_off(key, ts)

    def _member(self, guid, flags):
        # Some boss mechanics put a hostile unit on a player and log the player as its owner.
        if int(flags, 16) & HOSTILE and not guid.startswith(("Player-", "Pet-")):
            return None
        return self.group.find(guid)

    def _cast_ends(self, guid, ts, outcome):
        row = self.open_casts.pop(guid, None)
        if row:
            row[5], row[6] = ts, outcome

    def _damage(self, k, ts, e, spell, src, dst, src_enemy, dst_enemy, direct):
        amount = int(e[DAMAGE[k]])
        if src and dst_enemy:
            src.damage[not direct, spell] += amount
            self.fights.append(ts)
            self.group_damage.append((ts, amount))
            if self.boss:
                src.boss_damage += amount
                if e[6] == self.boss["name"] and k != "SWING_DAMAGE" and int(e[15]):
                    self.boss["hp"] = int(e[14]) / int(e[15])
        elif src_enemy and dst:
            self.fights.append(ts)
            if e[5] == dst.guid:
                dst.taken[spell] += amount
                self.hits.append((ts, dst, amount))
                self._last_hit[dst] = ts, spell
            if k == "SWING_DAMAGE":
                self.enemy_melee += 1
                self.enemy_melee_hits += 1
                if e[5] == dst.guid:
                    dst.melee_faced += 1
                    dst.melee_hits += 1
        if k == "SWING_DAMAGE" and direct and dst_enemy and e[19] == RAGE and int(e[21]) > 0:
            src.swings += 1
            src.capped += int(e[20]) >= int(e[21])

    def _player_cast(self, ts, e, spell, src, direct):
        if not direct:
            src.pet_casts[spell] += 1
            return
        src.casts[spell] += 1
        src.cast_times[spell].append(ts)
        if spell == "Feign Death":
            self._feign[src.guid] = ts
        if len(e) > 25 and e[12] == src.guid:
            if e[22] == MANA and int(e[24]) > 0:
                src.mana.append((ts, int(e[23]) / int(e[24])))
            elif e[22] == RAGE:
                src.cast_cost[spell] += int(e[25]) / 10    # the log stores rage times ten
        if spell in classes.INTERRUPTS and e[5].startswith(("Creature-", "Vehicle-")):
            src.kicks.append((ts, spell, e[5]))
            self.stuns.append((ts, e[5], src, spell, None))

    def _aura(self, k, ts, e, spell, src, dst, dst_enemy):
        if dst and e[5] == dst.guid and e[12] == "BUFF":
            if e[1] == e[5]:
                dst.self_buffs.add(spell)
            key = ("buff", dst, spell, dst.guid)
        elif dst and e[1] == e[5] == dst.guid and e[12] == "DEBUFF" and spell not in classes.CLASS_OF:
            dst.self_debuffs.add(spell)
            return
        elif src and dst_enemy and e[12] == "DEBUFF":
            key = ("debuff", src, spell, e[5])
            if k == "SPELL_AURA_APPLIED" and spell in classes.STUNS:
                self.stuns.append((ts, e[5], src, spell, None))
        else:
            return
        if k == "SPELL_AURA_APPLIED":
            self.seen_auras.add(key)
            self.auras.setdefault(key, ts)
        else:
            self._aura_seen(key)
            if k == "SPELL_AURA_REMOVED" and key in self.auras:
                self._aura_off(key, ts)

    def _aura_seen(self, key):
        """A buff that is refreshed, removed or listed without having been applied was up since we came in."""
        if key not in self.seen_auras:
            self.seen_auras.add(key)
            self.auras.setdefault(key, self.visit_start)

    def _aura_off(self, key, ts):
        self.aura_times[key[:3]].append((self.auras.pop(key), ts))

    def _close_attempt(self, ts, won, length=None):
        if self.boss:
            self.boss.update(t1=ts, won=won, length=length or ts - self.boss["t0"])
            self.attempts.append(self.boss)
            self.boss = None

    def _end_visit(self, visit):
        self._close_attempt(visit.t1, None)
        for key in list(self.auras):
            self._aura_off(key, visit.t1)
        self.open_casts.clear()
        self.seen_auras.clear()

    # results that need the whole run

    def _finish(self):
        self.inside = sum(v.t1 - v.t0 for v in self.run.visits)
        self.combat = merge([(t, t + COMBAT_GAP) for t in self.fights])
        self.combat = [[a, max(a + 1, b - COMBAT_GAP)] for a, b in self.combat]
        self.combat_seconds = sum(b - a for a, b in self.combat)
        damage = sum(p.total for p in self.players)
        healing = sum(sum(p.heal.values()) for p in self.players)
        self.tank = self.healer = None
        if self.players and self.run.raid:
            self._raid_roles()
        elif self.players:
            t = max(self.players, key=lambda p: p.melee_faced)
            if t.melee_faced and t.melee_faced >= 0.4 * sum(p.melee_faced for p in self.players):
                self.tank = t
                t.role = "tank"
            h = max(self.players, key=lambda p: sum(p.heal.values()))
            if h is not t and healing and sum(h.heal.values()) >= 0.5 * healing and h.total < 0.15 * damage:
                self.healer = h
                h.role = "healer"
        for p in self.players:
            # Some boss effects are logged as if each player had cast them on themselves. An ability with a drawback, such as
            # Death Wish, puts a debuff on the player as well, but also a buff with the same name.
            for spell in p.self_debuffs - p.self_buffs - classes.COOLDOWNS:
                p.casts.pop(spell, None)
                p.cast_times.pop(spell, None)
            p.cls, p.spec = classes.detect(p.casts, p.class_id, p.role == "tank", p.role == "healer")
        self._match_stops()
        self._find_wipes()

    def _raid_roles(self):
        """A raid has several tanks and healers, so there is no self.tank or self.healer, only roles."""
        most = max(p.melee_faced for p in self.players)
        best = max(sum(p.heal.values()) for p in self.players)
        for p in self.players:
            healed = sum(p.heal.values())
            if most and p.melee_faced >= RAID_TANK * most:
                p.role = "tank"
            elif healed and healed >= RAID_HEALER * best and healed > 2 * p.total:
                p.role = "healer"

    def _cast_window(self, row):
        lengths = self.cast_len.get(row[3])
        return max(lengths) if lengths else DEFAULT_CAST

    def _match_stops(self):
        """Pair enemy casts that never finished with the stun or interrupt that landed on the caster."""
        by_target = defaultdict(list)
        for s in sorted(self.stuns, key=lambda s: s[0]):
            by_target[s[1]].append(s)
        casts_by = defaultdict(list)
        used = set()                     # interrupts that belong to a cast in the log
        for row in self.enemy_starts:
            casts_by[row[1]].append(row)
            row.append(None)
            if row[6] == "done":
                continue
            end = row[0] + self._cast_window(row) + 0.3
            if row[5] is not None:
                end = min(end, row[5] + 0.05)
            hits = [s for s in by_target[row[1]] if row[0] - 0.05 <= s[0] <= end]
            sure = [s for s in hits if s[4]]
            if hits:
                s = (sure or hits)[0]
                row[7] = "confirmed" if sure else "inferred"
                used.update(sure)
                self._stopped(row, s)
        # A channel has no line for its start, so the interrupt is the only sign of it.
        for s in self.stuns:
            if s[4] and s not in used:
                row = [s[0], s[1], "", s[4], s[5], s[0], "stopped or replaced", "confirmed"]
                self.enemy_starts.append(row)
                self._stopped(row, s)
        sure = [s for s in self.stuns if s[4]]
        self.kick_use = {}
        for p in self.players:
            use = defaultdict(lambda: [0, 0, Counter()])    # on a cast, not on a cast, casts that finished anyway
            for ts, spell, target in p.kicks:
                row = next((r for r in casts_by[target] if r[0] - 0.05 <= ts <= min(
                    r[5] or ts, r[0] + self._cast_window(r) + 0.3) + 0.05), None)
                worked = any(s[2] is p and s[1] == target and -0.05 <= s[0] - ts <= 1.5 for s in sure)
                use[spell][0 if row or worked else 1] += 1
                if row and row[6] == "done":
                    use[spell][2][row[3]] += 1
            self.kick_use[p] = use

    def _stopped(self, row, s):
        if row[4] != PHYSICAL:           # the same casts as in the group's numbers
            name = s[3].replace(" Effect", "").replace(" (Bear)", "")
            s[2].stops[row[7], name, row[3]] += 1
            self.stopped.append((s[0], s[2].key, name, row[2], row[3], row[7]))

    def _find_wipes(self):
        deaths = sorted(((t, p, l) for p in self.players for t, l in p.deaths), key=lambda d: d[0])
        for a in self.attempts:
            a["deaths"] = [(t, p) for t, p, _ in deaths if a["t0"] <= t <= a["t1"] + 5]
        self.trash_wipes = []
        everyone = max(2, math.ceil(RAID_WIPE * len(self.players)) if self.run.raid else len(self.players))
        cluster = []
        for t, p, local in deaths + [(float("inf"), None, None)]:
            if cluster and t - cluster[-1][0] > WIPE_GAP:
                outside = not any(a["t0"] <= cluster[0][0] <= a["t1"] + 5 for a in self.attempts)
                if outside and len({c[1] for c in cluster}) >= everyone:
                    self.trash_wipes.append(cluster)
                cluster = []
            cluster.append((t, p, local))
        self.deaths = deaths

    def cooldowns(self, p, t0=None, t1=None):
        """Cooldowns and items a player used, in order. Known ones, plus anything never used twice in a minute."""
        used = []
        for spell, times in p.cast_times.items():
            low = spell.lower()
            rare = len(times) <= 15 and all(b - a >= 60 for a, b in zip(times, times[1:]))
            known = spell in classes.COOLDOWNS or "potion" in low or "tonic" in low
            if known or (rare and not any(w in low for w in NOT_CD)):
                for t in times:
                    if t0 is None or t0 - 1 <= t <= t1:
                        used.append((t, spell))
        return list(dict.fromkeys(s for _, s in sorted(used)))


def join(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else "none"


def compute(run, rules=None, analysis=None):
    """rules: optional callable (class, spec) -> list of rules, used to report spells that were never cast.
    analysis: of this run, if there is one already."""
    a = analysis or Analysis(run)
    facts, more = {}, {}    # more: the end of long lists, only for comparing with the next run

    def put(id, text, label, num=None, kind="text", rest=False):
        (more if rest else facts)[id] = {"text": text, "label": label, "num": num, "kind": kind}

    def count(id, n, label, one=None, many=None, rest=False):
        put(id, plural(n, one, many) if one else number(n), label, n, "count", rest)

    def share(id, x, label, rest=False): put(id, percent(x), label, round(x, 5), "share", rest)
    def amount(id, n, label, rest=False): put(id, number(n), label, n, "amount", rest)
    def secs(id, x, label): put(id, plural(round(x), "second"), label, round(x, 2), "seconds")

    total = sum(p.total for p in a.players) or 1
    boss_total = sum(p.boss_damage for p in a.players) or 1
    tank, healer = a.tank, a.healer
    wipes = [x for x in a.attempts if x["won"] is False]
    killed = list(dict.fromkeys(x["name"] for x in a.attempts if x["won"]))
    pulled = list(dict.fromkeys(x["name"] for x in a.attempts))

    put("run.minutes", plural(round(a.inside / 60), "minute"), f"Time inside the {'raid' if run.raid else 'dungeon'}", round(a.inside / 60, 2), "amount")
    count("run.bosses_killed", len(killed), "Bosses killed", "boss", "bosses")
    count("run.bosses_pulled", len(pulled), "Bosses pulled", "boss", "bosses")
    count("run.boss_wipes", len(wipes), "Wipes on bosses", "wipe")
    count("run.trash_wipes", len(a.trash_wipes), "Wipes outside boss fights", "wipe")
    count("run.wipes", len(wipes) + len(a.trash_wipes), "All wipes", "wipe")
    count("run.deaths", len(a.deaths), "Player deaths", "death")
    amount("run.damage", total, "Damage by the group")
    count("run.players", len(a.players), "People in the group", "person", "people")
    if run.raid:
        amount("run.healing", sum(sum(p.heal.values()) for p in a.players), "Healing by the raid, without overhealing")
        for role in ("tank", "healer"):
            count(f"run.{role}s", sum(p.role == role for p in a.players), f"People who were a {role}", role)
    if a.fights:
        put("run.fight_minutes", plural(round(a.combat_seconds / 60), "minute"), "Time spent fighting",
            round(a.combat_seconds / 60, 2), "amount")
    magic = [r for r in a.enemy_starts if r[4] != PHYSICAL]
    stopped = [r for r in magic if r[7]]
    if magic:
        count("run.enemy_casts", len(magic), "Enemy spell casts started (not weapon attacks)", "cast")
        count("run.enemy_casts_confirmed", sum(r[7] == "confirmed" for r in magic),
              "Enemy spell casts interrupted (not weapon attacks), confirmed by the log", "cast")
        count("run.enemy_casts_inferred", sum(r[7] == "inferred" for r in magic),
              "Enemy spell casts (not weapon attacks) that probably stopped because a stun or interrupt landed (inferred, "
              "not confirmed)", "cast")
        share("run.enemy_casts_stopped_share", len(stopped) / len(magic),
              "Share of enemy spell casts stopped, confirmed and inferred together")
        for spell, n in Counter(r[3] for r in magic).most_common(8):
            count(f"run.enemy_casts.{slug(spell)}", n, f"Enemy {spell} casts started", "cast")
            count(f"run.enemy_casts_stopped.{slug(spell)}", sum(r[3] == spell for r in stopped),
                  f"Enemy {spell} casts stopped, confirmed and inferred", "cast")
    for i, w in enumerate(a.trash_wipes, 1):
        put(f"run.trash_wipe.{i}.time", clock(w[0][2]), f"Time of trash wipe {i}", None, "time")
        put(f"run.trash_wipe.{i}.first", w[0][1].name, f"First to die in trash wipe {i}")
        secs(f"run.trash_wipe.{i}.spread", w[-1][0] - w[0][0], f"First to last death in trash wipe {i}")

    players = []
    for p in sorted(a.players, key=lambda p: -p.total):
        _player_facts(a, p, total, boss_total, count, share, amount, secs, put, rules)
        pet = any(x[0] for x in p.damage)
        players.append({"key": p.key, "name": p.name, "class": p.cls, "spec": p.spec, "role": p.role, "pet": pet,
                        "role_label": classes.role_label(p.cls, p.spec, p.role),
                        "share": "Healer" if p.role == "healer" else facts[f"{p.key}.share"]["text"],
                        "boss_share": "Healer" if p.role == "healer" else facts[f"{p.key}.boss_share"]["text"]})

    bosses = [_boss_facts(a, name, count, share, amount, secs, put) for name in pulled]
    a.names.update(p.name for p in a.players)
    a.names.add(run.name)
    local = a.first_local
    recorder = a.group.players.get(a.group.recorder)
    return {
        "version": 1, "run_id": run.id, "instance": run.instance, "dungeon": run.name,
        "date": f"{local:%b} {local.day}, {local.year}", "short_date": f"{local:%b} {local.day}",
        "started": run.visits[0].t0, "ended": run.end,
        "recorder": recorder.name if recorder else "", "tank": tank.key if tank else "",
        "healer": healer.key if healer else "", "players": players, "bosses": bosses,
        "unreadable_lines": a.bad[0], "names": sorted(a.names), "facts": facts, "more": more,
        **({"raid": True} if run.raid else {}),
    }


def _player_facts(a, p, total, boss_total, count, share, amount, secs, put, rules):
    k, n, raid = p.key, p.name, a.run.raid
    most = lambda dungeon, raids: raids if raid else dungeon    # shorter lists for a raid, because it has so many players
    own = p.total or 1
    for id, x, where in (("share", p.total / total, ""), ("boss_share", p.boss_damage / boss_total, " on bosses")):
        put(f"{k}.{id}", f"{100 * x:.1f}%", f"{n}: share of the group's damage{where}", round(x, 5), "share")
    amount(f"{k}.damage", p.total, f"{n}: damage done")
    pet = sum(v for (is_pet, _), v in p.damage.items() if is_pet)
    if pet:
        amount(f"{k}.pet_damage", pet, f"{n}: damage by pets")
        share(f"{k}.pet_share", pet / own, f"{n}: pets' part of {n}'s damage")
    by_spell = Counter()
    for (is_pet, spell), v in p.damage.items():
        by_spell["Pet " + spell if is_pet else spell] += v
    for i, (spell, v) in enumerate(by_spell.most_common()):
        amount(f"{k}.damage.{slug(spell)}", v, f"{n}: {spell} damage", rest=i >= most(10, 4))
        share(f"{k}.damage_share.{slug(spell)}", v / own, f"{n}: {spell} as part of {n}'s damage", rest=i >= most(10, 4))
    casts = Counter(p.casts)
    base = lambda spell: spell.replace(" (Bear)", "")
    did = {base(s) for s in casts}
    for r in (rules(p.cls, p.spec) if rules else []):
        for spell in r["spells"]:
            # Not for spells the enemies or the pet use: a rule can be about those as well.
            if base(spell) not in did and (spell in classes.CLASS_OF or spell in a.names - a.enemy_spells - set(p.pet_casts)):
                casts.setdefault(spell, 0)
    for i, (spell, v) in enumerate(casts.most_common()):
        # No casts of a lasting buff proves nothing, it can come from before the dungeon. Its uptime is listed below.
        if _castable(p, spell, v) and (v or not classes.lasting(spell, own=True)):
            count(f"{k}.casts.{slug(spell)}", v, f"{n}: {spell} casts", "cast", rest=i >= 60 or raid and i >= 12 and v > 0)
            if spell in classes.INTERRUPTS and spell not in a.kick_use[p]:
                a.kick_use[p][spell]     # makes an entry with zeros
    for i, (spell, v) in enumerate(p.pet_casts.most_common()):
        count(f"{k}.pet_casts.{slug(spell)}", v, f"{n}: pet {spell} casts", "cast", rest=i >= most(6, 2))
    for i, (spell, v) in enumerate(p.immune.most_common()):
        count(f"{k}.immune.{slug(spell)}", v, f"{n}: {spell} on enemies immune to it", "time", rest=i >= most(6, 2))
    if p.avoided["PARRY"]:
        count(f"{k}.parried", p.avoided["PARRY"], f"{n}: attacks parried by enemies", "attack")

    if p.swings >= 50:
        share(f"{k}.capped_swings", p.capped / p.swings, f"{n}: melee swings that landed with rage already full")
    for spell, (hit, miss, finished) in a.kick_use[p].items():
        s = base(spell)
        count(f"{k}.{slug(s)}.on_cast", hit, f"{n}: {s} used on an enemy that was casting", "time")
        count(f"{k}.{slug(s)}.no_cast", miss, f"{n}: {s} used on an enemy that was not casting", "time")
        if finished:
            count(f"{k}.{slug(s)}.cast_finished", sum(finished.values()),
                  f"{n}: {s} used mid-cast but the enemy finished the cast anyway", "time")
            put(f"{k}.{slug(s)}.cast_finished.spells", join(f"{x} ({v})" for x, v in finished.most_common()),
                f"{n}: which casts finished despite {s}")
        if p.cast_cost[spell] and miss:
            put(f"{k}.{slug(s)}.no_cast_rage", f"{number(p.cast_cost[spell] / (hit + miss) * miss)} rage",
                f"{n}: rage spent on {s} while nothing was being cast")
    for how, word in (("confirmed", "confirmed by the log"), ("inferred", "inferred: a stun or interrupt landed mid-cast")):
        row = {s: v for s, v in p.stops.items() if s[0] == how}
        if row:
            count(f"{k}.stops_{how}", sum(row.values()), f"{n}: enemy spell casts stopped (not weapon attacks), {word}", "cast")
            put(f"{k}.stops_{how}.with", join(f"{s} ({v})" for s, v in _sum(row, 1).most_common()), f"{n}: casts stopped with, {how}")
            put(f"{k}.stops_{how}.spells", join(f"{s} ({v})" for s, v in _sum(row, 2).most_common(6)), f"{n}: enemy spells stopped, {how}")

    healed = sum(p.heal.values())
    if healed and (p.role == "healer" or healed >= 0.1 * sum(sum(q.heal.values()) for q in a.players)):
        over = sum(p.over.values())
        amount(f"{k}.healing", healed, f"{n}: healing done, without overhealing")
        share(f"{k}.overheal", over / (healed + over), f"{n}: share of healing that was overhealing")
        if raid:
            share(f"{k}.healing_share", healed / sum(sum(q.heal.values()) for q in a.players), f"{n}: share of the raid's healing")
        for spell, v in p.heal.most_common(most(5, 3)):
            if v:
                share(f"{k}.heal_share.{slug(spell)}", v / healed, f"{n}: {spell} as part of {n}'s healing")
                share(f"{k}.overheal.{slug(spell)}", p.over[spell] / (v + p.over[spell]), f"{n}: {spell} overhealing")
        if a.tank and a.tank is not p:
            share(f"{k}.heal_to_tank", p.heal_to[a.tank.key] / healed, f"{n}: share of healing that went to {a.tank.name}")
        tanks = [q for q in a.players if q.role == "tank"]
        if raid and tanks and p not in tanks:
            share(f"{k}.heal_to_tanks", sum(p.heal_to[q.key] for q in tanks) / healed, f"{n}: share of healing that went to the tanks")
    if p.role == "healer" and p.mana:
        count(f"{k}.low_mana_casts", sum(m < LOW_MANA for _, m in p.mana), f"{n}: casts made with mana below {LOW_MANA:.0%}", "cast")
        put(f"{k}.low_mana", f"{LOW_MANA:.0%}", f"{n}: the mana level that counts as low")
        share(f"{k}.lowest_mana", min(m for _, m in p.mana), f"{n}: lowest mana seen at a cast")
    if p.dispels:
        count(f"{k}.dispels", sum(p.dispels.values()), f"{n}: harmful effects removed", "effect")
        for i, (spell, v) in enumerate(p.dispels.most_common()):
            count(f"{k}.dispels.{slug(spell)}", v, f"{n}: {spell} removed", "time", rest=i >= most(6, 3))

    faced = sum(q.melee_faced for q in a.players)
    if faced:
        count(f"{k}.melee_faced", p.melee_faced, f"{n}: enemy melee swings aimed at {n}, hits and misses", "swing")
        if p is a.tank or raid and p is a.players[0]:    # once
            count("run.enemy_melee", faced, "Enemy melee swings aimed at players, hits and misses", "swing")
        share(f"{k}.melee_share", p.melee_faced / faced, f"{n}: share of enemy melee swings aimed at {n}")
    amount(f"{k}.taken", sum(p.taken.values()), f"{n}: damage taken")
    for i, (spell, v) in enumerate(p.taken.most_common()):
        rank = " (the biggest source)" if i == 0 else ""
        amount(f"{k}.taken.{slug(spell)}", v, f"{n}: damage taken from enemy {spell}{rank}",
               rest=i >= most(6, 3) and "cleave" not in spell.lower())
    count(f"{k}.deaths", len(p.deaths), f"{n}: deaths", "death")

    if a.combat_seconds:
        rows = []
        cast_names = {s for q in a.players for s in q.casts}
        for (kind, who, spell), times in a.aura_times.items():
            if who is p:
                rows.append((spell in p.casts or kind == "buff" and (spell in cast_names or spell in casts),
                             overlap(merge(times), a.combat) / a.combat_seconds, kind, spell))
        # A buff to keep up that was never there gets a line as well.
        never = {s for s in casts if classes.lasting(s, own=True) and _castable(p, s, casts[s])} - {r[3] for r in rows}
        rows += [(True, 0, "buff", s) for s in never]
        for i, (cast, x, kind, spell) in enumerate(sorted(rows, reverse=True)):
            what = f"{n}: {spell} was on {n}" if kind == "buff" else f"{n}: {spell} was on at least one enemy"
            share(f"{k}.uptime.{slug(spell)}" if kind == "buff" else f"{k}.debuff_uptime.{slug(spell)}", min(x, 1),
                  f"{what}, share of fighting time", rest=not cast or (i >= most(14, 5) and spell not in never))


def _sum(rows, i):
    out = Counter()
    for key, v in rows.items():
        out[key[i]] += v
    return out


def _boss_facts(a, name, count, share, amount, secs, put):
    tries = [x for x in a.attempts if x["name"] == name]
    b = slug(name) or f"boss-{tries[0]['id']}"
    out = {"key": b, "name": name, "wiped": any(x["won"] is False for x in tries), "killed": any(x["won"] for x in tries),
           "attempts": []}
    count(f"boss.{b}.attempts", len(tries), f"{name}: attempts", "attempt")
    count(f"boss.{b}.wipes", sum(x["won"] is False for x in tries), f"{name}: wipes", "wipe")
    tank, healer = a.tank, a.healer
    for i, x in enumerate(tries, 1):
        id, what = f"boss.{b}.{i}", f"{name}, attempt {i}"
        t0, t1 = x["t0"], x["t1"]
        result = {True: "Kill", False: "Wipe", None: "Not finished"}[x["won"]]
        put(f"{id}.name", f"{ordinal(i)} attempt", f"{what}: how to refer to it")
        put(f"{id}.time", clock(x["local"]), f"{what}: start time", None, "time")
        if a.run.raid:
            put(f"{id}.length", minutes(x["length"]), f"{what} ({result.lower()}): length", round(x["length"], 2), "seconds")
        else:
            secs(f"{id}.length", x["length"], f"{what} ({result.lower()}): length")
        row = {"label": f"{ordinal(i)} ({clock(x['local'])})", "result": result, "length": f"{x['length']:.0f} s"}
        if x["hp"] is not None and x["won"] is False:
            share(f"{id}.boss_health", x["hp"], f"{what}: boss health last seen")
        if tank:
            taken = sum(v for t, p, v in a.hits if p is tank and t0 <= t <= t1)
            healed = sum(v for t, _, p, v in a.heals if p is tank and t0 <= t <= t1)
            amount(f"{id}.tank_taken", taken, f"{what}: damage on {tank.name}")
            amount(f"{id}.tank_healed", healed, f"{what}: healing on {tank.name}")
            first = next((t for t, p, _ in a.hits if p is tank and t0 <= t <= t1), None)
            if first:
                secs(f"{id}.first_hit", first - t0, f"{what}: pull to first damage on {tank.name}")
            used = a.cooldowns(tank, t0, t1)
            put(f"{id}.tank_cooldowns", join(used), f"{what}: cooldowns and items {tank.name} used")
            row.update(taken=number(taken), healed=number(healed), cooldowns=", ".join(used) or "None")
        if healer:
            first = next((t for t, h, _, _ in a.heals if h is healer and t0 <= t <= t1), None)
            if first:
                secs(f"{id}.first_heal", first - t0, f"{what}: pull to {healer.name}'s first heal")
            row["first_heal"] = f"{first - t0:.0f} s in" if first else "None"
        if a.run.raid:
            _raid_attempt(a, x, id, what, row, count, put)
        elif x["deaths"]:
            put(f"{id}.death_order", ", ".join(p.name for _, p in x["deaths"]), f"{what}: order of deaths")
        if x["deaths"]:
            put(f"{id}.first_death", x["deaths"][0][1].name, f"{what}: first to die")
            secs(f"{id}.first_death_at", x["deaths"][0][0] - t0, f"{what}: pull to first death")
            if len(x["deaths"]) > 1:
                secs(f"{id}.death_spread", x["deaths"][-1][0] - x["deaths"][0][0], f"{what}: first to last death")
            if healer:
                mana = [m for t, m in healer.mana if t0 - 60 <= t <= x["deaths"][0][0]]
                if mana:
                    share(f"{id}.healer_mana", mana[-1], f"{what}: {healer.name}'s mana at the last cast before the first death")
        out["attempts"].append(row)
    if a.run.raid:
        won = next((x for x in tries if x["won"]), None)
        left = [x["hp"] for x in tries if x["won"] is False and x["hp"] is not None]
        if left and not won:
            share(f"boss.{b}.best", min(left), f"{name}: lowest boss health seen in a wipe")
        out.update(kill_length=minutes(won["length"]) if won else "", best=percent(min(left)) if left and not won else "",
                   deaths=sum(len(x["deaths"]) for x in tries))
    return out


def _raid_attempt(a, x, id, what, row, count, put):
    """One player's death says little in a raid. How many died, who went first and what killed them says more."""
    dead = x["deaths"]
    count(f"{id}.deaths", len(dead), f"{what}: player deaths", "death")
    if dead:
        put(f"{id}.death_order", ", ".join(p.name for _, p in dead[:FIRST_DEATHS]), f"{what}: the first to die, in order")
        blows = Counter(a.killed_by[t, p.key] for t, p in dead if (t, p.key) in a.killed_by)
        if blows:
            put(f"{id}.killed_by", join(f"{s} ({v})" for s, v in blows.most_common(4)), f"{what}: last hits before the deaths, most common first")
            row["killed_by"] = ", ".join(f"{s} ({v})" for s, v in blows.most_common(2))
    row.update(length=minutes(x["length"]), deaths=str(len(dead)), first=", ".join(p.name for _, p in dead[:3]) or "Nobody",
               health="" if x["won"] else "Unknown" if x["hp"] is None else percent(x["hp"]))


def _castable(p, spell, casts):
    """Skip zero-cast lines for spells of another class (a rules file may mention them)."""
    return casts > 0 or classes.CLASS_OF.get(spell) in (p.cls, None)
