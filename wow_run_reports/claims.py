"""Finds claims about the game in general, in an answer that should only tell what happened in one run.

validate.py looks for a spell with a verb in the present tense ("Swipe hits ...") and for words like "stacks". People ask the bot
anything, so its answers get this on top: every part of every sentence has to tell what happened, say that the log doesn't
show it, or be about one of the players. It knows no grammar, only words that give a claim away. A good answer that is
rejected costs another try; a claim that gets through is a rule nobody checked. So when in doubt it rejects.
"""
import re

PLAYER, NAME, VALUE = "\x02", "\x01", "\x00"    # what stands for a player, another name from the log, and a placeholder

_NOT = r"(?:not|n['’]t)"
_SHOW = r"(?:show|say|tell|record|track|cover|include|have|hold|list|contain|mention|give|reveal|explain|separate|split)"
_LOG = r"\b(?:logs?|data|details)\b"
# The log can't answer it. About the log or about us, so "Holy Light doesn't have a cooldown" is not one.
UNKNOWN = re.compile(
    rf"\b(?:logs?|data|details|it|that|this|they|which)\s+(?:(?:also|only|just|alone|itself)\s+)?(?:does|do|did)\s*{_NOT}\s+(?:\w+ly\s+|even\s+|also\s+)?{_SHOW}\b|"
    rf"\b(?:we|i|you|anyone|the logs?|the data|it)\s+(?:can\s?not|can['’]t|could\s?n['’]t|could not|do not|don['’]t)\s+(?:\w+ly\s+|even\s+)?(?:tell|say|see|know|show|work out|answer|be sure)\b|"
    rf"\b(?:can\s?not|can['’]t|is{_NOT}|is not|are{_NOT}|are not|was{_NOT}|was not)\s+(?:be\s+)?(?:told|seen|known|shown|recorded|logged|tracked|answered|worked out|possible to (?:tell|say|see|know))\b|"
    rf"\b(?:is|are)\s*{_NOT}\s+(?:(?:something|part|anything)\s+)?(?:of\s+|in\s+|that\s+)*(?:the|this|our)\s+(?:combat\s+)?{_LOG}|"
    rf"\bno way to (?:tell|say|see|know)\b|\b(?:is|are)\s+missing\W*$|{_LOG}\s+(?:only\s+(?:shows?|has|have|lists?|records?|tells?)|(?:shows?|has|have|holds?|says?|gives?)\s+(?:no|nothing|neither))\b|"
    rf"\bit\s+has\s+nothing\s+(?:on|about)\b|\b(?:it|this|that)\s+only\s+(?:shows|lists|records|tells|covers)\b|\b(?:is|are)\s+(?:only\s+)?(?:listed|shown|logged|recorded|counted)\b|"
    rf"\bnothing in (?:the|this) {_LOG}|\b(?:is|are|stays?|remains?)\s+(?:unknown|unclear)\b", re.I)

# Words that begin a new claim. Not a plain "and" or comma: those also join names, so what follows is looked at more closely.
_JOINS = r"(?:but|because|since|although|though|however|yet|whereas|while|(?<!\bif )so(?!\s+(?:many|much|far|few|that)\b))"
_JOIN = re.compile(rf",?\s+{_JOINS}\b\s*", re.I)
_CUT = re.compile(rf",?\s+{_JOINS}\b\s*|,\s+|"
                  r"\s+(?=and\s+(?:it|they|that|this|there|\w+\s+(?:is|are|has|have|should|can|must|will))\b)", re.I)
INDIRECT = re.compile(r"\b(?:whether|if|how|why)\b[^,.;:]*", re.I)
_INDIRECT = re.compile(r"^\W*(?:and |or |nor )?(?:only |just |not )?(?:what|which|who|whose|why|how|where|when|whether|if|or|nor)\b", re.I)
_PAST = re.compile(r"\b(?:was|were|wasn['’]t|weren['’]t|did|didn['’]t|had|hadn['’]t|got|took|went|came|died|fell|rose|kept|left|made|ran|held|stood|began|"
                   r"lost|outran|wore|struck|caught|fought|felt|gave|saw|found|led|won|dealt|spent|brought|knew|grew|broke|drew|threw|beat|sat|sent|meant|built|(?!need|speed|indeed|bleed|feed|exceed|proceed|succeed)\w{2,}ed)\b", re.I)
_MAYBE_PAST = re.compile(r"\b(?:hit|cast|put|let|hurt|cut|set|cost|spread)\b", re.I)    # the same in the present
_KIND = r"(?:bosses|enemies|mobs|creatures|adds|demons|undead|elementals|humanoids|beasts|casters|tanks|healers|players|paladins|warriors|hunters|druids|" \
        r"priests|mages|rogues|shamans|warlocks|bears|pets|spells|abilities|cooldowns|heals|interrupts|buffs|debuffs|potions|trinkets|fights|pulls|groups|people)"
_SMALL = r"(?:in|on|at|of|and|or|from|with|without|for|to|by|than|that|who|which|we|there|here|during|before|after|as|per|like|into|onto|over|under|" \
         r"between|because|but|so|when|where|if|while|then|instead|together|only|left|alive|apart|around|too|again|up|out|early|earlier|late|later|first|last|each|more|most)"
_KINDS_DO = re.compile(rf"\b{_KIND}\s+(?:(?:always|never|usually|often|also|still|just|only|normally|generally)\s+)*(?!{_SMALL}\b)([a-z]\w+)", re.I)
_WHEN = re.compile(r"\b(?:when(?:ever)?|if(?! so\b| not\b)|unless|until|once)\b", re.I)
_GENERAL = re.compile(r"\b(?:should|must|ought|needs? to|have to|has to|always|never|usually|normally|typically|generally|often|tends? to|can|will|best to|worth|better to|"
                      r"supposed to|known to|enrages?|in general|as a rule)\b", re.I)
_BE = re.compile(r"\b(?:is|are|isn['’]t|aren['’]t|has|have|does|do|gets?|makes?|means|helps?|works?|gives?|drops?|needs?|takes?|comes?|goes|hits|deals|heals|kills|lets|"
                 r"allows?|causes?|leaves?|keeps?|adds?|grants?|provides?|triggers?|summons?|becomes?|hurts|resists?|scales?)\b", re.I)
_THIS = re.compile(r"^\W*(?:and\s+|which\s+)?(?:that|this|those|these|there|here|it|they|which|who|nobody|no one|everyone|everybody|the (?:rest|others?|first|last|next|only|biggest|"
                   r"longest|shortest|answer|review|log|data|difference|numbers?|gap))\b", re.I)
_ORDER = re.compile(r"^\W*(?:and\s+|then\s+|so\s+|please\s+|just\s+)*(?:save|use|keep|hold|wait|pop|cast|focus|stand|kill|interrupt|stop|start|try|avoid|move|pull(?! by)|swap|switch|"
                    r"stay|heal|taunt|burn|press|bring|wear|get|make|let|watch|spread|stack|dispel|kick|do|don['’]t|never|always|remember|drink|eat|equip|respec|take|go)\b", re.I)
_ASKS = re.compile(r"^\W*(?:does|do|did|is|are|was|were|has|have|had|can|could|would|should|what|which|who|how|why|when|where)\b", re.I)
_HERE = re.compile(r"^\W*here (?:are|is) (?:the|each|all|our) [^,.;]*[,.:]?$", re.I)
_ASIDE = re.compile(r"^\W*(?:when|if|while|once|and if|and when)\b", re.I)


def sentences(text): return [s for s in re.split(r"(?<=[.?!;:])\s+", text.strip()) if re.search(r"\w|[\x00-\x02]", s)]
def _split(by, text): return [p.strip() for p in by.split(text) if p and re.search(r"\w|[\x00-\x02]", p)]


def says_unknown(part): return bool(UNKNOWN.search(part))


def not_only_unknown(text):
    """The first part of a text that does more than say what the log can't tell, or ""."""
    for sentence in sentences(text):
        for clause in _split(_JOIN, sentence):
            if _HERE.search(clause) and NAME not in clause:    # "so here are the pulls"
                continue
            if not says_unknown(clause):
                return clause
            known = False
            for part in _split(_CUT, clause):
                known = known or says_unknown(part)
                if not says_unknown(part) and not (known and _INDIRECT.search(part)) and (
                        NAME in part or any(x.search(part) for x in (_BE, _PAST, _GENERAL, _ORDER, _KINDS_DO))):
                    return part
    return ""


def general(part):
    """Does this part of a sentence claim how the game works, or give advice that is about nobody?"""
    if says_unknown(part):
        return False
    kinds = _KINDS_DO.search(part)
    if kinds and not _PAST.fullmatch(kinds[1]):
        return True
    if _PAST.search(part) or PLAYER in part:
        return False
    if _ORDER.search(part):
        return NAME not in part
    if VALUE in part or _MAYBE_PAST.search(part) and not _WHEN.search(part):
        return bool(_GENERAL.search(part)) and NAME not in part
    return bool(_WHEN.search(part) or _GENERAL.search(part)) or bool(_BE.search(part)) and not _THIS.search(part)


def loose(text, asks=False):
    """The first general claim in a text, or "". asks: the text is a question, which may wonder about anything."""
    for sentence in sentences(text):
        found = _split(_CUT, sentence)
        if asks and sentence.rstrip().endswith("?"):
            found = found[bool(_ASKS.search(sentence)):-1]
        for part in found:
            if general(part) and not (asks and _ASIDE.search(part)):
                return part
    return ""
