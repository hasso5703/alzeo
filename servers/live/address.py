"""Which of Live's two voices a sentence names: OpenCode, which acts, or the relay, which only answers.

Read before any model: a sentence that names its voice goes to it, whatever a classifier would guess. A sentence that
names neither is left to the classifiers, as before. Asking not to pass a sentence on keeps it with the relay, even
when it names OpenCode; asking to pass it on sends it to OpenCode, even when it starts by naming the relay.
"""

import re
import unicodedata

import speechlang as sl

LEAD = r"(?:(?:alors|bon|bah|ben|ok|okay|et|mais|donc|non|oui|eh|he|hey|dis|euh|so|well|and|but|now|right)[ ,]+)*"
FR = {
    "agent": r"open ?-?co(?:de|rd)s?",
    "relay": r"(?:le |au )?relais?(?: vocal)?",
    # not to pass it on to OpenCode, named: stays with the relay even when OpenCode is spoken to
    "keep": (
        r"\bsans (?:\w+ ){{0,3}}?(?:renvoy|transmet|transfer|envoy|fair\w* suivre)\w* (?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:ne|n) (?:\w+ ){{0,3}}?(?:renvoi|transmet|transf[e]r|envoi|dis|dites)\w* (?:\w+ ){{0,2}}?(?:pas|rien|plus) "
        r"(?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:ne|n) (?:dois|doit|devais|devait|faut|fallait) (?:pas|plus|rien) (?:\w+ ){{0,2}}?(?:renvoy|transmet|transfer|envoy)\w* "
        r"(?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:uniquement|seulement|juste) (?:en tant que|comme) (?:le )?relais",
    ),
    # not to pass "it" on, the sentence itself (forwarding verbs only: "ne l'envoie pas" may be about a mail): stays
    # with the relay unless OpenCode is the one spoken to
    "keep_it": (
        r"\bsans (?:le |la |les |l |ca |rien )(?:renvoy|transmet|transfer|fair\w* suivre)\w*",
        r"\b(?:ne|n) (?:le |la |les |l |lui |rien )(?:renvoi|transmet|transf[e]r)\w* (?:pas|plus)\b",
        r"\b(?:ne|n) (?:dois|doit|devais|devait|faut|fallait) (?:pas|plus) (?:le |la |les |l |rien )(?:renvoy|transmet|transfer)\w*",
    ),
    # to pass it on to OpenCode, or who is spoken to
    "send": r"\b(?:renvoi\w*|transmet\w*|transfer\w*|envoi\w*|envoy\w*|dis|dise|dises|dire|demande\w*|fai\w* suivre)"
    r"(?: le| la| les| lui| ca| cela| ceci| tout ca)? (?:a |au )(?:toi )?{agent}\b",
    "talk": r"\b(?:je|j) (?:te |vous )?(?:parl|m adress)\w* (?:a |au )?(?:toi )?,? ?{name}\b",
    "start": r"^" + LEAD + r"(?:toi )?{name}\b *(?:,|:|tu |toi |t |est ce que |peux tu |pourrais tu |dis moi |reponds )",
    "end": r"(?:,|\btoi) *{name} *[?.!]*$",
    "you_are": r"\b(?:tu es|toi tu es|t es) {name}\b",
}
EN = {
    "agent": r"open ?-?co(?:de|rd)s?",
    "relay": r"(?:the )?(?:voice )?relay",
    "keep": (
        r"\bwithout (?:\w+ ){{0,2}}?(?:pass|send|forward|relay|transmit|tell)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"\b(?:don t|do not|dont|never) (?:\w+ ){{0,2}}?(?:pass|send|forward|relay|transmit|tell)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"\b(?:only|just) (?:as )?(?:the )?relay\b",
    ),
    "keep_it": (
        r"\bwithout (?:passing|forwarding|relaying) (?:it|this|that|anything)\b",
        r"\b(?:don t|do not|dont|never) (?:pass|forward|relay) (?:it|this|that|anything)\b",
    ),
    "send": r"\b(?:pass|send|forward|relay|transmit|tell|ask)(?: it| this| that| them)? (?:to |on to )?{agent}\b",
    "talk": r"\b(?:i m|i am|im) (?:talking|speaking) to (?:you )?,? ?{name}\b",
    "start": r"^" + LEAD + r"{name}\b *(?:,|:|can you |could you |please |you |tell me |answer )",
    "end": r", *{name} *[?.!]*$",
    "you_are": r"\byou(?: re| are) {name}\b",
}
RULES = {"fr": FR, "en": EN}
# in the other languages, only a sentence that starts by naming OpenCode ("OpenCode, ...") is known to be for it
OTHER = re.compile(r"^" + FR["agent"] + r"\b *[,:]")
HESITATION = set("hmm hm hmmm mm mmm mmh mhm euh heu euhm uh um umm erm ah oh eh bah ben pff pfff ouf hein huh bon".split())
ACK = {
    "fr": {"ouais", "ouai", "oui", "ok", "okay", "d accord", "dac", "yeah", "yes", "super", "top", "parfait", "tres bien",
           "je vois", "merci", "oui oui", "ouais ouais", "ok ok", "ah oui", "ah ok", "ah d accord", "oh ok", "cool"},
    "en": {"yeah", "yes", "yep", "yup", "ok", "okay", "right", "sure", "cool", "great", "i see", "got it", "thanks",
           "thank you", "ok ok", "oh ok", "ah ok", "alright", "all right"},
}


def flat(text):
    """Lower case, no accents, apostrophes and dashes as spaces; commas and end punctuation kept."""
    s = unicodedata.normalize("NFKD", str(text).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[\u2019'`\u2010-\u2015-]", " ", s)
    s = re.sub(r"[^\w,?.!:]+", " ", s)
    return re.sub(r" +", " ", s).strip()


def addressee(text, lang=None):
    """'agent', 'relay' or None, for a sentence in a language whose names and phrasings are known."""
    rules = RULES.get(lang or sl.lang())
    if not rules:
        return "agent" if OTHER.search(flat(text)) else None
    s, agent = flat(text), rules["agent"]
    if any(re.search(p.format(agent=agent), s) for p in rules["keep"]):
        return "relay"
    if re.search(rules["send"].format(agent=agent), s):
        return "agent"
    named = {
        who
        for who in ("agent", "relay")
        for form in ("talk", "start", "end", "you_are")
        if re.search(rules[form].format(name=rules[who]), s)
    }
    if named == {"agent"}:
        return "agent"
    if named == {"relay"} or (not named and any(re.search(p, s) for p in rules["keep_it"])):
        return "relay"
    return None



def backchannel(text, working, lang=None):
    """A sound that asks for nothing: a hesitation at any time, or "ouais", "ok", "merci" while OpenCode works and
    nothing waits for an answer. No answer is due, and none is made up: the relay once answered a "Yeah" with a step
    OpenCode had not reached."""
    words = re.sub(r"[,?.!:]+", " ", flat(text)).split()
    if not words:
        return False
    if all(w in HESITATION for w in words):
        return True
    return working and " ".join(words) in ACK.get(lang or sl.lang(), ())

