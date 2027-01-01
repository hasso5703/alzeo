"""Which of Live's two voices a sentence names: OpenCode, which acts, or the relay, which only answers.

Read before any model, and only where it is sure: a sentence that names its voice goes to it, whatever a classifier
would guess; a sentence that names neither is left to the classifiers, as before. Keeping a sentence with the relay is
the costly mistake (an instruction meant for OpenCode is then not passed on), so it happens only when the relay is
named, or when the sentence says not to involve OpenCode, and never when the sentence also asks to pass something on.
"""

import re
import unicodedata

import speechlang as sl

OPENERS = ("alors|bon|bah|ben|ok|okay|et|mais|donc|non|oui|ouais|eh|hé|he|hey|dis|euh|so|well|and|but|now|right|no|yes"
           "|yeah|salut|bonjour|bonsoir|coucou|hello|hi")
LEAD = r"(?:(?:" + OPENERS.replace("hé|", "") + r")[ ,]+)*"
GAP = r"(?:(?!oubli|hesit|forget|hesitat)\w+ )"  # "n'oublie pas de le transmettre" asks to pass it on
FR = {
    "agent": r"open ?-?co(?:de?|rd)s?",
    # "relais" is a common word too (un relais électrique, prendre le relais): named alone, or "le relais" spoken to
    "relay": r"relais?(?: vocal)?",
    # not to involve OpenCode, named: stays with the relay even when OpenCode is spoken to
    # not to involve OpenCode, as the person's own instruction opening its clause ("ne dis rien à OpenCode", "tu ne dois
    # pas le lui transférer", "réponds sans le dire à OpenCode"), never a description ("le script ne demande plus la clé
    # à OpenCode"): stays with the relay, unless the sentence also asks to pass something on
    "keep": (
        r"(?:^|[,;:] *)" + r"CLAUSE(?:reponds|repond|reponds moi|dis moi|parle moi|explique moi|fais le|fais ca)\b[^,;:]*"
        r"\bsans GAP{{0,3}}?(?:renvoy|transmet|transfer|envoy|fair\w* suivre|demand|dire|le dire|en parler)\w* "
        r"(?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"(?:^|[,;:] *)CLAUSE(?:(?:tu|vous) )?(?:ne|n) GAP{{0,3}}?(?:renvoi|transmet|transf[e]r|envoi|dis|dites|demande|parle)\w* "
        r"(?:\w+ ){{0,2}}?(?:pas|rien|plus|jamais) (?:\w+ ){{0,3}}?(?:a |au |de ){agent}\b",
        r"(?:^|[,;:] *)CLAUSE(?:(?:tu|vous|il) )?(?:ne|n) (?:dois|doit|devais|devait|faut|fallait) (?:pas|plus|rien) GAP{{0,2}}?"
        r"(?:renvoy|transmet|transfer|envoy|dire|demand)\w* (?:\w+ ){{0,3}}?(?:a |au ){agent}\b",
        r"\b(?:uniquement|seulement|juste) (?:en tant que|comme) (?:le )?relais",
    ),
    # to pass it on to OpenCode, named: read on the text with its accents (an imperative, an infinitive or a
    # subjunctive, never a past participle: "demandé" is no request)
    "send": r"\b(?:renvoie|renvoies|renvoyer|renvoyez|transmets|transmettre|transmettes|transmette|transmettez|transf[eè]re"
    r"|transf[eè]res|transf[eé]rer|transf[eé]rez|envoie|envoies|envoyer|envoyez|dis|dise|dises|dire|dites|demande|demandes"
    r"|demander|demandez|rappelle|rappeler|rappelez|pr[eé]viens|pr[eé]venir|pr[eé]venez|explique|expliquer|expliquez"
    r"|signale|signaler|signalez|pr[eé]cise|pr[eé]ciser|pr[eé]cisez|fais suivre|faire suivre|faites suivre)(?: le| la"
    r"| les| lui| leur| ça| ca| cela| ceci| tout ça| tout ca)? (?:à|a|au) (?:toi )?{agent}\b"
    r"|\b(?:pr[eé]viens|pr[eé]venir|pr[eé]venez|avertis|avertir|avertissez|informe|informer|informez)(?: aussi)? {agent}\b",
    # to pass "it" on to "him", the one voice that can act on it ("transmets-le-lui", "dis-lui de mettre du bleu")
    "send_it": r"\b(?:transmet\w*|renvoie\w*|renvoyez|transf[eè]re\w*|transf[eé]rez|fais suivre|faites suivre|passe|passez)"
    r"(?: le| la| les| ca| ça)? lui\b|\b(?:dis|dites|rappelle|rappelez|explique|expliquez|demande|demandez) lui\b"
    r"|\bpr[eé]vien(?:s|z|nes)? le\b|\b(?:fais|faites) lui suivre\b"
    r"|\b(?:le |la |les )?lui (?:dire|demander|transmettre|renvoyer|expliquer|rappeler|faire suivre)\b",
    # what makes it no request: a negation before it, or right after it ("dis-lui rien"), the person speaking of
    # herself ("je lui dirai"), or a question about what was done ("tu l'as dit à OpenCode ?")
    "not": r"\b(?:ne|n|pas|jamais|sans|rien)\b",
    "after_not": r"^\s*(?:rien|pas|plus|jamais)\b",
    "self": r"\b(?:je|j|on)\b",
    "past": r"\b(?:ai|as|a|avons|avez|ont|avais|avait|avions|aviez|avaient)\s+(?:(?:le|la|les|l|lui|leur|y|en|me|m|te|t|deja"
    r"|déjà|bien|aussi|vraiment|pense|pensé|pense a|pensé à|reussi|réussi|reussi a|réussi à)\s+)*$",
    "talk": r"\b(?:je|j) (?:te |vous )?(?:parl|m adress)\w* (?:a |au )?(?:toi )?,? ?(?:le )?{name}\b"
    r"(?= *(?:[,?.!:]|$|pas\b|la\b|là\b|maintenant\b|seulement\b|uniquement\b))",
    # a bare name opens a sentence spoken to it, with or without its comma ("OpenCode peux-tu...", "Relais, ...")
    "start": r"^" + LEAD + r"(?:toi )?{name}\b *(?:,|:|tu |toi |t |est ce que |peux tu |pourrais tu |dis moi |reponds )",
    # "le relais, ..." is the relay only when spoken to after it: "le relais, mets-le sur la broche" is about a part
    "start_the": r"^" + LEAD + r"le {name}\b *, *(?:tu |toi |t |te )(?!le |la |les |l |lui )",
    # at the end: "..., relais ?", or "le relais" after a comma when the person speaks to "tu" ("tu es bête, le relais")
    "end": r"(?:,|\btoi) *{name} *[?.!]*$|(?=.*\b(?:tu|toi|t|te)\b).*(?:,|\btoi) *le {name} *[?.!]*$",
    "you_are": r"\b(?:tu es|toi tu es|t es) (?:le )?{name}\b",
}
EN = {
    "agent": r"open ?-?co(?:de?|rd)s?",
    "relay": r"(?:voice )?relay",
    "keep": (
        r"(?:^|[,;:] *)CLAUSE(?:answer|answer me|reply|tell me|talk to me|do it|do that)\b[^,;:]*\bwithout GAP{{0,2}}?"
        r"(?:pass|send|forward|relay|transmit|tell|ask|bother|involv)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"(?:^|[,;:] *)CLAUSE(?:(?:you|please|just) )?(?:don t|do not|dont|never) GAP{{0,2}}?(?:pass|send|forward|relay"
        r"|transmit|tell|ask|bother|involve)\w* (?:\w+ ){{0,3}}?(?:to |on to )?{agent}\b",
        r"\b(?:only|just) as (?:the )?relay\b",
    ),
    "send": r"\b(?:pass|send|forward|relay|transmit|tell|ask|remind)(?: it| this| that| them)?(?: on| along)? (?:to |on to )?"
    r"{agent}\b|\blet {agent} (?:know|handle|deal with|take over|take care|fix|do|check|run|try|look)\b",
    "send_it": r"\b(?:pass|forward|relay) (?:it|this|that) (?:on|along)\b|\bforward (?:it|this|that)\b"
    r"|\b(?:tell|ask) (?:him|it|them)\b|\blet (?:him|it|them) know\b",
    "not": r"\b(?:don t|do not|dont|never|not|without|no)\b",
    "after_not": r"^\s*(?:nothing|not)\b",
    "self": r"\b(?:i|i ll|i m|we|we ll|me)\b",
    "past": r"\b(?:did|didn t|have|has|had)\s+(?:(?:you|i|we|they|he|she|it)\s+)?(?:(?:already|also|really|ever|just"
    r"|actually|even|remember to|manage to|get to|remembered to|managed to)\s+)*$",
    "talk": r"\b(?:i m|i am|im) (?:talking|speaking) to (?:you )?,? ?(?:the )?{name}\b(?= *(?:[,?.!:]|$|not\b|now\b|only\b))",
    "start": r"^" + LEAD + r"{name}\b *(?:,|:|can you |could you |would you |will you |please |tell me |answer )",
    "start_the": r"^" + LEAD + r"the {name}\b *, *(?:you |can you |could you |will you |would you |tell me |answer )",
    "end": r", *(?:the )?{name} *[?.!]*$",
    "you_are": r"\byou(?: re| are) (?:the )?{name}\b",
}
# a clause's opening words before the instruction it gives
CLAUSE = r"(?:(?:" + "|".join(w for w in OPENERS.split("|") if w != "hé") + r"|alors|juste|just|please|stp|s il te plait) )*"
for rules in (FR, EN):
    rules["keep"] = tuple(k.replace("GAP", GAP).replace("CLAUSE", CLAUSE) for k in rules["keep"])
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
VOCATIVE = re.compile(r"^\s*(?:(?:" + OPENERS + r")[\s,]+)*(?:(?:toi|the)\s+)?(?:open\s?-?co(?:de?|rd)s?|relais?(?:\s+vocal)?"
                      r"|(?:voice\s+)?relay)\s*[,:]\s*", re.I)
# A stop that corrects the work rather than ends it: "arrête de toucher au CSS", "stop touching the CSS", or a stop
# followed by a second instruction. "arrête de travailler", "stop everything" or "stop, right now" still end it.
WORK = r"(?:travailler|bosser|tout|suite|faire ca|faire ça)\b"
NEXT = (r"(?:regarde|mets|fais|ajoute|enleve|enlève|supprime|lis|ouvre|change|remplace|continue|passe|verifie|vérifie|utilise"
        r"|ecris|écris|corrige|reprends|garde|look|put|make|add|remove|delete|read|open|replace|go|check|use|write|fix"
        r"|keep|try)\b")
CORRECTION = re.compile(r"^(?:arr[eê]te[sz]?|stoppe[sz]?)\s+(?:de\s|d\s|d['’])(?!" + WORK + r")"
                        r"|^stop\s+(?!every|any|some|nothing|working|running|doing|it\b|that\b|this\b)\w+ing\b"
                        r"|(?:[,;]|\s(?:et|puis|ensuite|and|then))\s+" + NEXT + r"(?!\s+(?:pas|plus|rien|jamais)\b)", re.I)
MOST = 1000  # characters read: a turn of speech is far shorter, and a regex stays linear in practice


# a negation of forgetting or hesitating asks to do it: "il ne faut pas oublier de", "sans oublier de", "oublie pas de"
FORGET = (r"\b(?:ne|n)\b[^,;]*?\b(?:oubli|h[eé]sit)\w*(?:\s+pas)?|\bsans\s+(?:oubli|h[eé]sit)\w*|\b(?:oubli|h[eé]sit)\w*\s+pas\b"
          r"|\b(?:don t|do not|dont|never)\s+(?:forget|hesitate)\b")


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


def request(rules, s, pattern):
    """A match of `pattern` in `s` that is a request: in its clause, no negation before it nor right after it, no
    person speaking of herself before it, and no past tense's auxiliary right before it."""
    for m in re.finditer(pattern, s):
        # "n'oublie pas de", "don't forget to", "n'hésite pas à": no negation of the request itself
        clause = re.sub(FORGET, " ", re.split(r"[,;?.!:]", s[: m.start()])[-1])
        if not (
            re.search(rules["not"], clause)
            or re.search(rules["self"], clause)
            or re.search(rules["past"], clause)
            or re.match(rules["after_not"], s[m.end():])
        ):
            return True
    return False


def asks_to_send(rules, text):
    """A request to pass the sentence on to OpenCode: naming it ("dis à OpenCode", "tell OpenCode"), or "him" ("dis-lui",
    "pass it on"); never a question about what was passed on, a negation, or the person's own plan."""
    return request(rules, low(text), rules["send"].format(agent=rules["agent"])) or request(rules, flat(text), rules["send_it"])


def addressee(text, lang=None):
    """'agent', 'relay' or None, for a sentence in a language whose names and phrasings are known."""
    rules = RULES.get(lang or sl.lang())
    if not rules:
        return "agent" if OTHER.search(flat(str(text)[:MOST])) else None
    text = str(text)[:MOST]
    s, agent = flat(text), rules["agent"]
    asked = asks_to_send(rules, text)
    if not asked and any(re.search(p.format(agent=agent), s) for p in rules["keep"]):
        return "relay"
    named = {
        who
        for who in ("agent", "relay")
        for form in ("talk", "start", "start_the", "end", "you_are")
        if re.search(rules[form].format(name=rules[who]), s)
    }
    if named == {"agent"} or asked:
        return "agent"
    return "relay" if named == {"relay"} else None


def correction(text):
    """A stop said to OpenCode that corrects the work rather than ends it."""
    return bool(CORRECTION.search(bare(str(text)[:MOST]).strip()))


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
