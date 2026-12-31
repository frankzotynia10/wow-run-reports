"""Works out class, spec and role from the spells a player casts."""
from collections import Counter

# Spells only one class can cast.
CLASS_SPELLS = {
    "druid": "Swipe|Maul|Bear Form|Dire Bear Form|Cat Form|Travel Form|Aquatic Form|Moonkin Form|Mark of the Wild|"
             "Gift of the Wild|Thorns|Rejuvenation|Regrowth|Healing Touch|Wrath|Moonfire|Starfire|Faerie Fire|"
             "Faerie Fire (Feral)|Demoralizing Roar|Challenging Roar|Shred|Rake|Claw|Lacerate|Mangle|Barkskin|"
             "Frenzied Regeneration|Bash|Feral Charge (Bear)|Tranquility|Innervate|Rebirth|Swiftmend|Hurricane",
    "hunter": "Auto Shot|Aimed Shot|Arcane Shot|Multi-Shot|Serpent Sting|Scorpid Sting|Viper Sting|Concussive Shot|"
              "Raptor Strike|Mongoose Bite|Hunter's Mark|Volley|Rapid Fire|Bestial Wrath|Call Pet|Mend Pet|"
              "Revive Pet|Feign Death|Aspect of the Hawk|Aspect of the Cheetah|Immolation Trap|Freezing Trap|"
              "Frost Trap|Explosive Trap|Steady Shot|Kill Command",
    "mage": "Fireball|Frostbolt|Arcane Missiles|Fire Blast|Scorch|Pyroblast|Blizzard|Cone of Cold|Frost Nova|"
            "Arcane Explosion|Polymorph|Counterspell|Evocation|Blink|Ice Block|Flamestrike|Arcane Intellect|"
            "Ice Barrier|Combustion|Arcane Power|Arcane Blast|Mage Armor|Ice Armor|Mana Shield",
    "paladin": "Holy Light|Flash of Light|Holy Shock|Purify|Cleanse|Lay on Hands|Divine Shield|Divine Protection|"
               "Hammer of Justice|Consecration|Judgement|Blessing of Kings|Blessing of Wisdom|Blessing of Might|"
               "Blessing of Protection|Blessing of Freedom|Seal of Righteousness|Seal of Command|Seal of Light|"
               "Seal of Wisdom|Seal of the Crusader|Devotion Aura|Retribution Aura|Concentration Aura|"
               "Righteous Fury|Holy Shield|Exorcism|Holy Strike|Crusader Strike",
    "priest": "Smite|Flash Heal|Greater Heal|Heal|Lesser Heal|Renew|Prayer of Healing|Power Word: Shield|"
              "Power Word: Fortitude|Shadow Word: Pain|Mind Blast|Mind Flay|Shadowform|Psychic Scream|Fade|"
              "Inner Fire|Dispel Magic|Vampiric Embrace|Holy Fire|Mind Control|Desperate Prayer|Penance",
    "rogue": "Sinister Strike|Backstab|Eviscerate|Slice and Dice|Kick|Gouge|Evasion|Vanish|Stealth|Ambush|"
             "Cheap Shot|Kidney Shot|Rupture|Garrote|Sprint|Blade Flurry|Adrenaline Rush|Hemorrhage|Mutilate|Sap",
    "shaman": "Lightning Bolt|Chain Lightning|Healing Wave|Lesser Healing Wave|Chain Heal|Earth Shock|Flame Shock|"
              "Frost Shock|Stormstrike|Searing Totem|Windfury Totem|Strength of Earth Totem|Mana Spring Totem|"
              "Stoneskin Totem|Grounding Totem|Tremor Totem|Lightning Shield|Purge|Ghost Wolf|Rockbiter Weapon|"
              "Windfury Weapon|Lava Lash|Riptide",
    "warlock": "Shadow Bolt|Corruption|Immolate|Curse of Agony|Curse of the Elements|Curse of Weakness|Life Tap|"
               "Drain Life|Drain Soul|Searing Pain|Conflagrate|Rain of Fire|Hellfire|Siphon Life|Death Coil|"
               "Summon Imp|Summon Voidwalker|Summon Succubus|Summon Felhunter|Banish|Soul Fire|Incinerate",
    "warrior": "Heroic Strike|Whirlwind|Bloodthirst|Mortal Strike|Execute|Cleave|Hamstring|Overpower|Sunder Armor|"
               "Battle Shout|Demoralizing Shout|Challenging Shout|Pummel|Shield Bash|Shield Block|Shield Wall|"
               "Shield Slam|Revenge|Taunt|Charge|Intercept|Bloodrage|Berserker Rage|Death Wish|Recklessness|"
               "Battle Stance|Defensive Stance|Berserker Stance|Thunder Clap|Slam|Last Stand|Victory Rush",
}
CLASS_OF = {}
for _cls, _spells in CLASS_SPELLS.items():
    for _s in _spells.split("|"):
        CLASS_OF[_s] = None if _s in CLASS_OF else _cls

# Spells that point to a spec. The spec with the most casts of its spells wins.
SPEC_SPELLS = {
    "druid": {"bear": "Swipe|Maul|Lacerate|Dire Bear Form|Bear Form|Demoralizing Roar|Growl|Primal Bite",
              "cat": "Shred|Rake|Claw|Ferocious Bite|Rip|Shifting Power",
              "balance": "Wrath|Starfire|Moonfire|Moonkin Form|Hurricane",
              "restoration": "Healing Touch|Rejuvenation|Regrowth|Swiftmend|Tranquility|Wild Growth"},
    "mage": {"fire": "Fireball|Scorch|Pyroblast|Fire Blast|Flamestrike|Combustion",
             "frost": "Frostbolt|Blizzard|Cone of Cold|Ice Barrier|Ice Lance",
             "arcane": "Arcane Missiles|Arcane Blast|Arcane Power|Presence of Mind"},
    "paladin": {"holy": "Holy Light|Flash of Light|Holy Shock|Divine Favor",
                "protection": "Holy Shield|Righteous Fury|Consecration|Avenger's Shield",
                "retribution": "Seal of Command|Crusader Strike|Repentance|Holy Strike|Judgement"},
    "priest": {"holy": "Flash Heal|Greater Heal|Heal|Renew|Prayer of Healing|Power Word: Shield|Penance",
               "shadow": "Mind Blast|Mind Flay|Shadow Word: Pain|Shadowform|Vampiric Embrace"},
    "shaman": {"restoration": "Healing Wave|Lesser Healing Wave|Chain Heal|Riptide|Mana Tide Totem",
               "enhancement": "Stormstrike|Lava Lash|Windfury Weapon",
               "elemental": "Lightning Bolt|Chain Lightning|Elemental Mastery|Lava Burst"},
    "warrior": {"fury": "Whirlwind|Bloodthirst|Death Wish|Berserker Rage|Berserker Stance|Pummel|Execute|Hamstring",
                "arms": "Mortal Strike|Sweeping Strikes|Overpower|Rend",
                "protection": "Shield Slam|Shield Block|Revenge|Sunder Armor|Taunt|Shield Wall|Last Stand"},
}
# Number just before the talents in COMBATANT_INFO. Only the ones seen in real logs.
INFO_CLASS = {1484: "druid", 1485: "hunter", 1486: "paladin", 1491: "warrior"}

STUNS = set("Bash|Hammer of Justice|Concussion Blow|Charge Stun|Intercept Stun|Cheap Shot|Kidney Shot|Gouge|War Stomp|"
            "Intimidation|Scatter Shot|Blind|Repentance|Psychic Scream|Intimidating Shout|Fear|Howl of Terror|"
            "Death Coil|Polymorph|Freezing Trap|Freezing Trap Effect|Pounce|Mace Stun Effect|Impact|"
            "Improved Concussive Shot|Sap|Maim|Celestial Focus|Starfire Stun|Revenge Stun|Holy Wrath|Silence".split("|"))
INTERRUPTS = set("Pummel|Shield Bash|Kick|Counterspell|Earth Shock|Wind Shear|Spell Lock|Silence|Feral Charge|"
                 "Feral Charge (Bear)|Feral Charge Effect|Skull Bash|Counter Shot|Rebuke|Silencing Shot".split("|"))
COOLDOWNS = set("Frenzied Regeneration|Barkskin|Challenging Roar|Bash|Enrage|Innervate|Tranquility|Rebirth|Shield Wall|"
                "Last Stand|Recklessness|Retaliation|Death Wish|Challenging Shout|Intimidating Shout|Bloodrage|"
                "Berserker Rage|Lay on Hands|Divine Shield|Divine Protection|Blessing of Protection|Divine Favor|"
                "Hammer of Justice|Rapid Fire|Bestial Wrath|Intimidation|Feign Death|Freezing Trap|Evasion|Vanish|"
                "Sprint|Blade Flurry|Adrenaline Rush|Ice Block|Evocation|Combustion|Arcane Power|Power Infusion|"
                "Fade|Desperate Prayer|Inner Focus|Healthstone|Survival Instincts|Stoneform|War Stomp".split("|"))
NOT_COOLDOWNS = ("form", "stance", "aspect of", "mark of", "blessing of", "aura", "thorns", "growl", "seal of",
                 "track ", "prowl", "stealth", "call pet", "revive pet", "feed pet", "unroll", "hearthstone",
                 "summon", "armor", "intellect", "fortitude", "agility", "remove curse", "abolish", "oath of")
# Buffs and debuffs that should stay up, so the time they were up says more than the number of casts.
LASTING_OWN = ("aspect of", "aura", "seal of", "battle shout", "inner fire", "mage armor", "ice armor", "lightning shield")
LASTING = LASTING_OWN + ("blessing of", "mark of", "gift of", "oath of", "thorns", "intellect", "fortitude", "faerie fire",
                         "hunter's mark")


def lasting(spell, own=False):
    """own: only the ones that are always on the caster as well."""
    return any(w in spell.lower() for w in (LASTING_OWN if own else LASTING))


def detect(casts, info_class=None, tanks=False, heals=False):
    """casts: Counter of spell name -> casts. Returns (class, spec); either can be ''."""
    votes = Counter()
    for spell, n in casts.items():
        if CLASS_OF.get(spell):
            votes[CLASS_OF[spell]] += min(n, 20)    # one spammed spell cannot outvote several others
    cls = votes.most_common(1)[0][0] if votes else INFO_CLASS.get(info_class, "")
    specs = SPEC_SPELLS.get(cls)
    if not specs:
        return cls, ""
    score = {s: sum(casts.get(x, 0) for x in names.split("|")) for s, names in specs.items()}
    if tanks:
        for s in ("bear", "protection"):
            if s in score:
                score[s] = score[s] * 3 + 1
    if heals:
        for s in ("holy", "restoration"):
            if s in score:
                score[s] = score[s] * 3 + 1
    best = max(score, key=score.get)
    return cls, best if score[best] else ""


def role_label(cls, spec, role):
    if not cls:
        return {"tank": "Tank", "healer": "Healer"}.get(role, "Damage")
    if role == "tank":
        return "Bear tank" if spec == "bear" else f"{cls.capitalize()} tank"
    if role == "healer":
        return f"{cls.capitalize()} healer"
    return f"{spec.capitalize()} {cls}" if spec else cls.capitalize()
