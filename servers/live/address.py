"""Which of Live's two voices a sentence names: OpenCode, which acts, or the relay, which only answers.

Read before any model: a sentence that names its voice goes to it, whatever a classifier would guess. A sentence that
names neither is left to the classifiers, as before. Asking not to pass a sentence on keeps it with the relay, even
when it names OpenCode; asking to pass it on sends it to OpenCode, even when it starts by naming the relay.
"""

import re
import unicodedata

import speechlang as sl

LEAD = (r"(?:(?:alors|bon|bah|ben|ok|okay|et|mais|donc|non|oui|eh|he|hey|dis|euh|so|well|and|but|now|right|salut|bonjour"
        r"|bonsoir|coucou|hello|hi)[ ,]+)*")
GAP = r"(?:(?!oubli|hesit|forget|hesitat)\w+ )"  # "n'oublie pas de le transmettre" asks to pass it on
FR = {
    "agent": r"open ?-?co(?:de?|rd)s?",
    # "relais" is a common word too (un relais électrique, prendre le relais): named alone, or "le relais" spoken to
    "relay": r"relais?(?: vocal)?",
    # not to pass it on to OpenCode, named: stays with the relay even when OpenCode is spoken to
    "keep": (
        r"\bsans GAP{{0,3}}?(?:renvoy|transmet|transfer|envoy|fair\w* suivre)\w* (?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:ne|n) GAP{{0,3}}?(?:renvoi|transmet|transf[e]r|envoi|dis|dites)\w* (?:\w+ ){{0,2}}?(?:pas|rien|plus) "
        r"(?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:ne|n) (?:dois|doit|devais|devait|faut|fallait) (?:pas|plus|rien) GAP{{0,2}}?(?:renvoy|transmet|transfer|envoy)\w* "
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
    # to pass it on: read on the text with its accents (an imperative, an infinitive or a subjunctive, never a past
    # participle: "demandé" is no request), and never after a past tense's auxiliary ("tu l'as envoyé à OpenCode ?")
    "send": r"\b(?:renvoie|renvoies|renvoyer|renvoyez|transmets|transmettre|transmettes|transmette|transmettez|transf[eè]re"
    r"|transf[eè]res|transf[eé]rer|transf[eé]rez|envoie|envoies|envoyer|envoyez|dis|dise|dises|dire|dites|demande|demandes"
    r"|demander|demandez|rappelle|rappeler|rappelez|pr[eé]viens|pr[eé]venir|pr[eé]venez|explique|expliquer|expliquez"
    r"|signale|signaler|signalez|pr[eé]cise|pr[eé]ciser|pr[eé]cisez|fais suivre|faire suivre|faites suivre)(?: le| la"
    r"| les| lui| leur| ça| ca| cela| ceci| tout ça| tout ca)? (?:à|a|au) (?:toi )?{agent}\b"
    r"|\b(?:pr[eé]viens|pr[eé]venir|pr[eé]venez|avertis|avertir|avertissez|informe|informer|informez)(?: aussi)? {agent}\b",
    # a past tense's auxiliary right before the verb ("tu l'as transfere a OpenCode ?": no accents, no request)
    "after": {"ai", "as", "a", "avons", "avez", "ont", "avais", "avait", "avions", "aviez", "avaient"},
    "clitic": {"l", "le", "la", "les", "lui", "leur", "y", "en", "me", "m", "te", "t", "nous", "vous"},
    # "transmets-le-lui", "dis-lui": passing it on, to the one voice that can act on it
    "send_it": r"\b(?:transmet\w*|renvoie\w*|transf[eè]re\w*|fais suivre)(?: le| la| les| ça| ca)? lui\b|\b(?:dis|rappelle|explique) lui\b"
    r"|\bpr[eé]viens le\b",
    "talk": r"\b(?:je|j) (?:te |vous )?(?:parl|m adress)\w* (?:a |au )?(?:toi )?,? ?(?:le )?{name}\b",
    "start": r"^" + LEAD + r"(?:toi )?{name}\b *(?:,|:|tu |toi |t |est ce que |peux tu |pourrais tu |dis moi |reponds )",
    # "le relais, ..." is the relay only when spoken to after it: "le relais, mets-le sur la broche" is about a part
    "start_the": r"^" + LEAD + r"le {name}\b *, *(?:tu |toi |t |te )",
    "end": r"(?:,|\btoi) *(?:le )?{name} *[?.!]*$",
    "you_are": r"\b(?:tu es|toi tu es|t es) (?:le )?{name}\b",
}
EN = {
    "agent": r"open ?-?co(?:de?|rd)s?",
    "relay": r"(?:voice )?relay",
    "keep": (
        r"\bwithout GAP{{0,2}}?(?:pass|send|forward|relay|transmit|tell)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"\b(?:don t|do not|dont|never) GAP{{0,2}}?(?:pass|send|forward|relay|transmit|tell)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"\b(?:only|just) as (?:the )?relay\b",
    ),
    "keep_it": (
        r"\bwithout (?:passing|forwarding|relaying) (?:it|this|that|anything)\b",
        r"\b(?:don t|do not|dont|never) (?:pass|forward|relay) (?:it|this|that|anything)\b",
    ),
    "send": r"\b(?:pass|send|forward|relay|transmit|tell|ask|remind|let)(?: it| this| that| them)?(?: on)? (?:to |on to )?{agent}\b",
    # "did you tell OpenCode", "have you sent it to OpenCode": a question about it
    "after": {"did", "do", "does", "have", "has", "had"},
    "clitic": {"you", "i", "we", "they", "he", "she", "it"},
    "send_it": r"\b(?:pass|forward|relay) (?:it|this|that) on\b|\bforward (?:it|this|that)\b|\btell (?:him|it|them)\b",
    "talk": r"\b(?:i m|i am|im) (?:talking|speaking) to (?:you )?,? ?(?:the )?{name}\b",
    "start": r"^" + LEAD + r"{name}\b *(?:,|:|can you |could you |would you |will you |please |tell me |answer )",
    "start_the": r"^" + LEAD + r"the {name}\b *, *(?:you |can you |could you |will you |would you |tell me |answer )",
    "end": r", *(?:the )?{name} *[?.!]*$",
    "you_are": r"\byou(?: re| are) (?:the )?{name}\b",
}
for rules in (FR, EN):
    rules["keep"] = tuple(k.replace("GAP", GAP) for k in rules["keep"])
RULES = {"fr": FR, "en": EN}
# in the other languages, only a sentence that starts by naming OpenCode ("OpenCode, ...") is known to be for it
OTHER = re.compile(r"^" + LEAD + FR["agent"] + r"\b *[,:]")
HESITATION = set("hmm hm hmmm mm mmm mmh mhm euh heu euhm uh um umm erm ah oh eh bah ben pff pfff ouf bon".split())
ACK = {
    "fr": {"ouais", "ouai", "oui", "ok", "okay", "d accord", "dac", "yeah", "yes", "super", "top", "parfait", "tres bien",
           "je vois", "merci", "oui oui", "ouais ouais", "ok ok", "ah oui", "ah ok", "ah d accord", "oh ok", "cool"},
    "en": {"yeah", "yes", "yep", "yup", "ok", "okay", "right", "sure", "cool", "great", "i see", "got it", "thanks",
           "thank you", "ok ok", "oh ok", "ah ok", "alright", "all right"},
}
VOCATIVE = re.compile(r"^\s*(?:(?:alors|bon|bah|ben|ok|okay|et|mais|donc|eh|hé|hey|dis|euh|so|well|and|but|now|salut|bonjour"
                      r"|bonsoir|coucou|hello|hi)[\s,]+)*(?:(?:toi|the)\s+)?(?:open\s?-?co(?:de?|rd)s?|relais?(?:\s+vocal)?"
                      r"|(?:voice\s+)?relay)\s*[,:]\s*", re.I)


def flat(text):
    """Lower case, no accents, apostrophes and dashes as spaces; commas and end punctuation kept."""
    s = unicodedata.normalize("NFKD", low(text))
    return "".join(c for c in s if not unicodedata.combining(c))


def low(text):
    """Lower case with its accents, apostrophes and dashes as spaces; commas and end punctuation kept."""
    s = unicodedata.normalize("NFC", str(text).lower())
    s = re.sub(r"[\u2019'`\u2010-\u2015-]", " ", s)
    s = re.sub(r"[^\w,?.!:]+", " ", s)
    return re.sub(r" +", " ", s).strip()


def asks_to_send(rules, text):
    """A request to pass the sentence on to OpenCode, never a question about what was passed on: the word right before
    the verb, past its pronouns and never past a comma, is no past tense's auxiliary ("c'est bon, dis à OpenCode" asks)."""
    s = low(text)
    for m in re.finditer(rules["send"].format(agent=rules["agent"]), s):
        clause = re.split(r"[,?.!:]", s[: m.start()])[-1].split()
        while clause and clause[-1] in rules["clitic"]:
            clause.pop()
        if not (clause and clause[-1] in rules["after"]):
            return True
    return bool(re.search(rules["send_it"], flat(text)))


def addressee(text, lang=None):
    """'agent', 'relay' or None, for a sentence in a language whose names and phrasings are known."""
    rules = RULES.get(lang or sl.lang())
    if not rules:
        return "agent" if OTHER.search(flat(text)) else None
    s, agent = flat(text), rules["agent"]
    if any(re.search(p.format(agent=agent), s) for p in rules["keep"]):
        return "relay"
    if asks_to_send(rules, text):
        return "agent"
    named = {
        who
        for who in ("agent", "relay")
        for form in ("talk", "start", "start_the", "end", "you_are")
        if re.search(rules[form].format(name=rules[who]), s)
    }
    if named == {"agent"}:
        return "agent"
    if named == {"relay"} or (not named and any(re.search(p, s) for p in rules["keep_it"])):
        return "relay"
    return None


def bare(text):
    """The sentence without the name it starts by ("OpenCode, oui" is a yes): for the checks of exact words."""
    return VOCATIVE.sub("", str(text), count=1) or str(text)


def backchannel(text, working, lang=None):
    """A sound that asks for nothing: a hesitation at any time, or "ouais", "ok", "merci" while OpenCode works and
    nothing waits for an answer. No answer is due, and none is made up: the relay once answered a "Yeah" with a step
    OpenCode had not reached. A one-word question ("Hein ?", "Ok ?") asks for something."""
    if str(text).rstrip().endswith("?") and len(flat(text).split()) <= 2:
        return False
    words = re.sub(r"[,?.!:]+", " ", flat(text)).split()
    if not words:
        return False
    if all(w in HESITATION for w in words):
        return True
    return working and " ".join(words) in ACK.get(lang or sl.lang(), ())
