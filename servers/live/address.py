"""The few things Live reads in code before any model: closed sets, never the open meaning of a sentence.

Natural speech says the same thing in many ways, and no list of words covers it: the classifiers read the meaning.
Code keeps only what is closed or safe. A sentence that opens with a name goes to it ("OpenCode, ..." to the agent
that acts, "Relais, ..." to the quick voice, for someone who knows how Live works); a hesitation asks for nothing;
the words of a stop or a yes are read without the name before them. Anything else is left to the classifiers.
"""

import re
import unicodedata

import speechlang as sl

OPENERS = ("alors|bon|bah|ben|ok|okay|et|mais|donc|non|oui|ouais|eh|he|hey|dis|euh|so|well|and|but|now|right|no|yes"
           "|yeah|salut|bonjour|bonsoir|coucou|hello|hi|hola|ciao|oi|ola")
AGENT = r"open ?-?co(?:de?|rd)s?"
# the name at the very start: with its comma, or followed by words that speak to it ("OpenCode peux-tu...")
START = {
    "agent": re.compile(r"^(?:(?:" + OPENERS + r")[ ,]+)*" + AGENT + r"\b *(?:,|:|tu |toi |t |est ce que |peux tu "
                        r"|pourrais tu |can you |could you |would you |will you |please )"),
    "relay": re.compile(r"^(?:(?:" + OPENERS + r")[ ,]+)*(?:relais?|relay)(?: vocal)?\b *[,:]"),
}
VOCATIVE = re.compile(r"^\s*(?:(?:" + OPENERS + r"|hé)[\s,]+)*(?:(?:toi|the)\s+)?(?:open\s?-?co(?:de?|rd)s?|relais?(?:\s+vocal)?"
                      r"|(?:voice\s+)?relay)\s*[,:]\s*", re.I)
# sounds that ask for nothing
HESITATION = set("hmm hm hmmm mm mmm mmh mhm euh heu euhm uh um umm erm ah oh eh bah ben pff pfff ouf bon".split())
# a short acknowledgement while the work runs and nothing waits for an answer, in every language Live speaks
ACK = {
    "fr": {"ouais", "ouai", "oui", "ok", "okay", "d accord", "dac", "yeah", "yes", "super", "top", "parfait", "tres bien",
           "je vois", "merci", "oui oui", "ouais ouais", "ok ok", "ah oui", "ah ok", "ah d accord", "oh ok", "cool"},
    "en": {"yeah", "yes", "yep", "yup", "ok", "okay", "right", "sure", "cool", "great", "i see", "got it", "thanks",
           "thank you", "ok ok", "oh ok", "ah ok", "alright", "all right"},
    "es": {"si", "vale", "ok", "okay", "claro", "genial", "perfecto", "gracias", "ya veo", "de acuerdo", "bien", "muy bien"},
    "it": {"si", "ok", "okay", "va bene", "certo", "perfetto", "grazie", "capito", "vedo", "bene", "benissimo"},
    "pt": {"sim", "ok", "okay", "ta", "certo", "beleza", "perfeito", "obrigado", "obrigada", "entendi", "legal", "otimo"},
    "hi": {"हाँ", "हां", "ठीक है", "ओके", "अच्छा", "बढ़िया", "धन्यवाद", "समझ गया", "ok", "okay"},
}
MOST = 1000  # characters read: a turn of speech is far shorter
ACK = {lang: {unicodedata.normalize("NFC", w) for w in words} for lang, words in ACK.items()}


def flat(text):
    """Lower case, no Latin accents, apostrophes and dashes as spaces; commas and end punctuation kept."""
    s = re.sub(r"[\u2019'`\u2010-\u2015-]", " ", str(text)[:MOST].lower())
    # Latin accents go (é -> e); the marks of other scripts stay, a Hindi vowel sign is part of its word
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not "\u0300" <= c < "\u0370")
    s = "".join(c if c.isalnum() or c in ",?.!:" or unicodedata.category(c)[0] == "M" else " " for c in s)
    return re.sub(r" +", " ", s).strip()


def addressee(text, lang=None):
    """'agent' or 'relay' for a sentence that opens with that name, else None: the classifiers decide."""
    s = flat(text)
    for who in ("agent", "relay"):
        if START[who].search(s):
            return who
    return None


def bare(text):
    """The sentence without the name it starts by ("OpenCode, oui" is a yes): for the checks of exact words."""
    return VOCATIVE.sub("", str(text)[:MOST], count=1) or str(text)


# a stop said alone, in every language Live speaks: the safety net when the model cannot be asked
STOP = {
    "fr": {"stop", "arrete", "arrete tout", "stop arrete tout", "laisse tomber", "annule", "annule tout", "stop stop", "attends"},
    "en": {"stop", "stop it", "stop everything", "wait", "cancel", "never mind", "drop it", "stop stop"},
    "es": {"para", "basta", "dejalo", "cancela", "para ya", "para todo"},
    "it": {"basta", "fermati", "stop", "lascia perdere", "annulla"},
    "pt": {"para", "chega", "deixa pra la", "cancela", "para tudo"},
    "hi": {"रुको", "बस", "रहने दो", "बंद करो"},
}


def stop_words(text, lang=None):
    """A sentence made only of stops ("Stop !", "Ok, arrête tout.", "Stop, laisse tomber.")."""
    known = STOP.get(lang or sl.lang(), ())
    chunks = [" ".join(w for w in part.split() if w not in ("ok", "okay", "non", "no", "bon", "alors"))
              for part in re.split(r"[,?.!:;\u0964]+", flat(text))]
    chunks = [unicodedata.normalize("NFC", c) for c in chunks if c]
    return bool(chunks) and all(c in known for c in chunks)


def backchannel(text, working, lang=None):
    """A sound that asks for nothing: a hesitation at any time, or "ouais", "ok", "merci" while OpenCode works and
    nothing waits for an answer. A one-word question ("Hein ?", "Ok ?") asks for something."""
    if str(text).rstrip().endswith("?") and len(flat(text).split()) <= 2:
        return False
    words = re.sub(r"[,?.!:\u0964]+", " ", flat(text)).split()
    if not words:
        return False
    if all(w in HESITATION for w in words):
        return True
    return working and unicodedata.normalize("NFC", " ".join(words)) in ACK.get(lang or sl.lang(), ())
