"""Builds small made-up combat logs. No real characters or realms."""
import os
from datetime import datetime, timedelta, timezone

BASE = datetime(2030, 1, 5, 20, 0, 0)    # wall clock in the log, at UTC-5
EPOCH = (BASE + timedelta(hours=5)).replace(tzinfo=timezone.utc).timestamp()
ZONE = 901

TANK = ("Player-1-0000000A", "Brakka-Testrealm-XX", "0x511")
HEAL = ("Player-1-0000000B", "Oswin-Testrealm-XX", "0x512")
HUNT = ("Player-1-0000000C", "Fenna-Testrealm-XX", "0x512")
STRANGER = ("Player-1-0000000F", "Zorbo-Testrealm-XX", "0x548")
PET = ("Pet-0-1-901-77-500-0100000001", "Biscuit", "0x1112")
NOBODY = ("0000000000000000", None, "0x80000000")


def mob(n=1, name="Cave Lurker", copy=77):
    return (f"Creature-0-1-{ZONE}-{copy}-600-{n:010X}", name, "0x10a48")


def unit(u):
    return f'{u[0]},{chr(34) + u[1] + chr(34) if u[1] else "nil"},{u[2]},0x80000000'


def adv(owner="0000000000000000", who="0000000000000000", hp=900, top=1000, power=(1, 100, 1000, 0)):
    return f"{who},{owner},{hp},{top},1,0,1,0,0,0,{','.join(map(str, power))},1.0,2.0,0,0.5,60"


class Log:
    """Times are in seconds from BASE."""

    def __init__(self):
        self.lines = []

    def raw(self, t, text):
        at = BASE + timedelta(seconds=t)
        self.lines.append(f"{at:%m/%d/%Y %H:%M:%S}.{at.microsecond // 1000:03d}-5  {text}")
        return self

    def enter(self, t, zone=ZONE, name="Test Cavern", difficulty=1):
        self.raw(t, "COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.60.1,PROJECT_ID,18")
        return self.raw(t, f'ZONE_CHANGE,{zone},"{name}",{difficulty}')

    def leave(self, t):
        return self.raw(t, 'ZONE_CHANGE,0,"Test Fields",0')

    def pull(self, t, name="Old Grumble", id=50, size=5, difficulty=1, zone=ZONE):
        return self.raw(t, f'ENCOUNTER_START,{id},"{name}",{difficulty},{size},{zone}')

    def end(self, t, won, ms, name="Old Grumble", id=50, size=5):
        return self.raw(t, f'ENCOUNTER_END,{id},"{name}",1,{size},{int(won)},{ms}')

    def swing(self, t, a, b, amount, power=(1, 100, 1000, 0), owner="0000000000000000", landed=True):
        body = f"{unit(a)},{unit(b)},{adv(owner, a[0], power=power)},{amount},{amount},-1,1,0,0,0,nil,nil,nil"
        self.raw(t, "SWING_DAMAGE," + body)
        return self.raw(t, "SWING_DAMAGE_LANDED," + body) if landed else self

    def hit(self, t, a, b, spell, amount, id=100, event="SPELL_DAMAGE", hp=900):
        return self.raw(t, f'{event},{unit(a)},{unit(b)},{id},"{spell}",0x1,{adv(who=b[0], hp=hp)},{amount},{amount},-1,1,0,0,0,nil,nil,nil,ST')

    def cast(self, t, a, spell, b=NOBODY, id=100, power=(1, 100, 1000, 0)):
        return self.raw(t, f'SPELL_CAST_SUCCESS,{unit(a)},{unit(b)},{id},"{spell}",0x1,{adv(who=a[0], power=power)}')

    def start(self, t, a, spell, school="0x10", id=700):
        return self.raw(t, f'SPELL_CAST_START,{unit(a)},{unit(NOBODY)},{id},"{spell}",{school}')

    def heal(self, t, a, b, spell, amount, over=0, id=200):
        return self.raw(t, f'SPELL_HEAL,{unit(a)},{unit(b)},{id},"{spell}",0x2,{adv(who=b[0])},{amount},{amount},{over},0,nil')

    def aura(self, t, what, a, b, spell, kind="BUFF", id=300):
        return self.raw(t, f'SPELL_AURA_{what},{unit(a)},{unit(b)},{id},"{spell}",0x1,{kind}')

    def interrupt(self, t, a, b, spell, stopped):
        return self.raw(t, f'SPELL_INTERRUPT,{unit(a)},{unit(b)},800,"{spell}",0x1,700,"{stopped}",16')

    def die(self, t, u, fake=0):
        return self.raw(t, f"UNIT_DIED,{unit(NOBODY)},{unit(u)},{fake}")

    def save(self, folder, stamp="010530_200000", tail=""):
        path = os.path.join(folder, f"WoWCombatLog-{stamp}.txt")
        with open(path, "wb") as f:
            f.write(("\r\n".join(self.lines) + "\r\n" + tail).encode())
        return path


def dungeon():
    """A run with a wipe and a kill on one boss, and a trash wipe. Leaves at 1200 s, back at 1300 s, out at 2000 s."""
    log = Log().enter(0)
    boss = mob(9, "Old Grumble")
    for t in range(10, 40):
        log.cast(t, TANK, "Swipe", mob()).hit(t, TANK, mob(), "Swipe", 50)
        log.cast(t, HUNT, "Auto Shot", mob()).hit(t, HUNT, mob(), "Auto Shot", 60, event="RANGE_DAMAGE")
        log.swing(t, mob(), TANK, 20)
        log.swing(t, PET, mob(), 30, power=(2, 100, 100, 0), owner=HUNT[0])
    for t in range(10, 40, 5):
        log.cast(t, HEAL, "Holy Light", TANK, power=(0, 500, 1000, 50)).heal(t, HEAL, TANK, "Holy Light", 100, 20)
    # A stranger passing by, and a trip that is over before it starts.
    log.hit(41, STRANGER, mob(3), "Stab", 9999)
    # One confirmed interrupt, one cast a stun stopped, one that finished.
    log.start(50, mob(4), "Frostbolt").cast(53, mob(4), "Frostbolt", TANK, id=700)
    log.start(60, mob(4), "Frostbolt").cast(61, TANK, "Feral Charge (Bear)", mob(4)).interrupt(61, TANK, mob(4), "Feral Charge", "Frostbolt")
    log.start(70, mob(4), "Frostbolt").aura(71, "APPLIED", TANK, mob(4), "Bash", "DEBUFF").start(76, mob(4), "Frostbolt")
    log.cast(79, mob(4), "Frostbolt", TANK, id=700)
    # First attempt: a wipe.
    log.pull(1000).swing(1004, boss, TANK, 300).hit(1005, TANK, boss, "Swipe", 100)
    log.cast(1020, HEAL, "Holy Light", TANK, power=(0, 900, 1000, 50)).heal(1020, HEAL, TANK, "Holy Light", 200)
    log.die(1050, TANK).die(1055, HEAL).die(1060, HUNT).end(1061, False, 61000)
    log.leave(1200).enter(1300)
    # Second attempt: a kill.
    log.pull(1400).swing(1402, boss, TANK, 400).hit(1405, HUNT, boss, "Auto Shot", 700, event="RANGE_DAMAGE")
    log.cast(1403, TANK, "Frenzied Regeneration").heal(1404, HEAL, TANK, "Holy Light", 350)
    log.die(1470, boss).end(1470, True, 70000)
    # A wipe on trash.
    log.swing(1800, mob(5), TANK, 900).die(1801, TANK).die(1810, HEAL).die(1830, HUNT)
    return log.leave(2000)


# A raid of 20 made-up people: two tanks, four healers and the rest. name -> what they cast.
RAIDERS = {
    "Tharn": "Sunder Armor|Revenge|Shield Slam", "Mossback": "Swipe|Maul|Lacerate",
    "Elira": "Greater Heal|Flash Heal|Renew", "Sunna": "Flash of Light|Holy Light", "Wendo": "Chain Heal|Healing Wave",
    "Pip": "Rejuvenation|Regrowth|Healing Touch", "Rusk": "Whirlwind|Bloodthirst|Execute", "Odda": "Mortal Strike|Overpower|Slam",
    "Vex": "Sinister Strike|Eviscerate|Slice and Dice", "Nim": "Backstab|Eviscerate|Rupture", "Corvin": "Auto Shot|Aimed Shot|Multi-Shot",
    "Talla": "Auto Shot|Arcane Shot|Volley", "Quill": "Frostbolt|Cone of Cold", "Ember": "Fireball|Scorch|Fire Blast",
    "Yara": "Arcane Missiles|Arcane Blast", "Morrow": "Shadow Bolt|Corruption|Curse of Agony", "Dusk": "Shadow Bolt|Immolate|Conflagrate",
    "Hale": "Mind Blast|Mind Flay|Shadow Word: Pain", "Bram": "Judgement|Crusader Strike|Consecration", "Suli": "Stormstrike|Lightning Bolt|Lava Lash",
}
RAID = {name: (f"Player-1-{0xB0 + n:08X}", f"{name}-Testrealm-XX", "0x511" if n == 0 else "0x514") for n, name in enumerate(RAIDERS)}
RAID_TANKS, RAID_HEALERS = list(RAIDERS)[:2], list(RAIDERS)[2:6]


def raid(size=20):
    """Kills the first boss, needs three tries for the second, wipes twice on the third."""
    log = Log().enter(0, name="Test Citadel")
    tanks, healers = ([RAID[n] for n in names] for names in (RAID_TANKS, RAID_HEALERS))

    def fight(start, length, boss, died=(), killer="Cinder Wave", left=0.0):
        for i in range(length):
            t = start + i
            for n, (name, spells) in enumerate(RAIDERS.items()):
                who, spell = RAID[name], spells.split("|")[(i + n) % (spells.count("|") + 1)]
                if i >= length - 25 and who in died:
                    continue
                if who in healers:
                    to = tanks[i % 2] if (i + n) % 3 else RAID["Vex"]
                    log.cast(t, who, spell, to, power=(0, max(80, 1000 - i * (2 + n % 3)), 1000, 50))
                    log.heal(t + .1, who, to, spell, 380 + 20 * n, 40 * (n - 1))
                else:
                    log.cast(t, who, spell, boss).hit(t + .1, who, boss, spell, 90 + 13 * ((n * 7 + i) % 11) - 60 * (who in tanks),
                                                       hp=round(1000 - 1000 * (1 - left) * (i + 1) / length))
            log.swing(t + .2, boss, tanks[0], 420).swing(t + .3, mob(40, "Citadel Guard"), tanks[1], 260)
            if i % 10 == 5:
                log.start(t + .4, boss, "Doom Bolt").cast(t + .6, RAID["Vex"], "Kick", boss)
                if i % 20 == 5:
                    log.interrupt(t + .6, RAID["Vex"], boss, "Kick", "Doom Bolt")
                else:
                    log.cast(t + 1.9, boss, "Doom Bolt", tanks[0], id=700)
        for n, who in enumerate(died):
            t = start + length - 22 + n
            log.hit(t, boss, who, killer if n % 4 else "Doom Bolt", 2400).die(t + .1, who)

    def attempt(start, length, name, id, won, died=(), killer="Cinder Wave", left=0.0):
        boss = mob(id, name)
        log.pull(start, name, id, size, 1)
        fight(start + 1, length - 2, boss, died, killer, left)
        log.end(start + length, won, length * 1000, name, id, size)

    everyone = list(RAID.values())
    fight(20, 40, mob(30, "Citadel Guard"))
    attempt(300, 150, "Warden Kolm", 61, True, everyone[8:9])
    attempt(700, 95, "The Ashen Twins", 62, False, everyone[6:] + everyone[:6], left=.62)
    attempt(1100, 170, "The Ashen Twins", 62, False, everyone[4:] + everyone[:4], "Melee", left=.17)
    attempt(1600, 215, "The Ashen Twins", 62, True, everyone[10:13])
    fight(2000, 30, mob(31, "Citadel Guard"), everyone[3:19], "Fire Breath")    # 16 of 20 on trash
    attempt(2400, 80, "Lord Vael", 63, False, everyone[2:] + everyone[:2], "Shadow Flood", left=.71)
    attempt(2800, 120, "Lord Vael", 63, False, everyone[5:] + everyone[:5], "Shadow Flood", left=.38)
    return log.leave(3100)


def raid_report(facts):
    """Text that passes the checks, for the raid above."""
    item = lambda text, **more: {"text": text, "basis": "log", "rules": [], **more}
    late = [("Stay up longer", "There were {{%s.deaths}}. A potion or a cooldown kept for the end of a long attempt could prevent one.",
             "Keep a potion for the end of a long attempt", "deaths", "lower"),
            ("More of it on bosses", "The share of damage on bosses was {{%s.boss_share}}. Saving the strongest attacks for a boss would help there.",
             "Save the strongest attacks for bosses", "boss_share", "higher"),
            ("Take fewer hits", "{{%s.taken}} damage landed here. Moving out earlier would make it easier for the healers.",
             "Move out earlier", "taken", "lower")]
    players = []
    for i, p in enumerate(facts["players"]):
        k, n = p["key"], p["name"]
        title, text, todo, metric, goal = late[i % 3]
        if p["role"] == "tank":
            did = f"{n} faced {{{{{k}.melee_share}}}} of the enemy swings and kept going through {{{{run.fight_minutes}}}} of fighting."
        elif p["role"] == "healer":
            did = f"{n} did {{{{{k}.healing_share}}}} of the healing, and {{{{{k}.heal_to_tanks}}}} of that went to the tanks."
        else:
            top = next(id for id in facts["facts"] if id.startswith(f"{k}.casts."))
            did = f"{n} did {{{{{k}.share}}}} of the damage and kept the pace up in every fight, with {{{{{top}}}}} of the most used ability."
        if p["role"] == "healer":
            change = item(f"{{{{{k}.overheal}}}} of the healing was overhealing. A smaller heal, or a short wait, would save mana for the end.",
                          title="Less overhealing", todo="Wait for damage before the next heal", metric=f"{k}.overheal", goal="lower")
        else:
            change = item(text % k, title=title, todo=todo, metric=f"{k}.{metric}", goal=goal)
        players.append({"player": k, "opening": did, "working": [], "change": [change]})
    bosses = []
    for b in facts["bosses"]:
        if b["wiped"]:
            id = f"boss.{b['key']}"
            bosses.append({"boss": b["key"], "opening": f"We made {{{{{id}.attempts}}}}. The first one lasted {{{{{id}.1.length}}}}.",
                           "after": f"In the {{{{{id}.1.name}}}} the first to die were {{{{{id}.1.death_order}}}}. The last hits were {{{{{id}.1.killed_by}}}}.",
                           "plan": [item(f"Agree on who heals whom before the pull. In the {{{{{id}.1.name}}}} there were {{{{{id}.1.deaths}}}}."),
                                    item(f"Call out the hit that ended the {{{{{id}.2.name}}}}: {{{{{id}.2.killed_by}}}}.")]})
    return {"summary": "We were inside for {{run.minutes}} and killed {{run.bosses_killed}} of the {{run.bosses_pulled:n}} we pulled. Warden Kolm "
                       "died on the {{boss.warden-kolm.1.name}}. The Ashen Twins took {{boss.the-ashen-twins.attempts}}. "
                       "Lord Vael is still standing, and our best attempt ended with {{boss.lord-vael.best}} of the health left.",
            "since_last_time": "", "players": players, "bosses": bosses}
