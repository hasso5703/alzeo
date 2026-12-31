"""Voice profiles belong to one conversation. No locale is taken from model output."""

import contextvars
import json
import re
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

BASE = Path(__file__).parent


class Profile(NamedTuple):
    name: str
    native: str
    package: str
    voices: tuple
    hello: str
    number: str
    point: str
    minus: str
    plus: str


PROFILES = {
    "fr": Profile(
        "French",
        "Français",
        "fr-de",
        ("ff_siwis",),
        "Bonjour, je t’écoute.",
        "zéro un deux trois quatre cinq six sept huit neuf",
        "virgule",
        "moins",
        "plus",
    ),
    "en": Profile(
        "English",
        "English",
        "en-es-it-pt",
        ("af_heart", "am_michael", "bf_emma", "bm_george"),
        "Hello, I’m listening.",
        "zero one two three four five six seven eight nine",
        "point",
        "minus",
        "plus",
    ),
    "es": Profile(
        "Spanish",
        "Español",
        "en-es-it-pt",
        ("ef_dora", "em_alex"),
        "Hola, te escucho.",
        "cero uno dos tres cuatro cinco seis siete ocho nueve",
        "coma",
        "menos",
        "más",
    ),
    "it": Profile(
        "Italian",
        "Italiano",
        "en-es-it-pt",
        ("if_sara", "im_nicola"),
        "Ciao, ti ascolto.",
        "zero uno due tre quattro cinque sei sette otto nove",
        "virgola",
        "meno",
        "più",
    ),
    "pt": Profile(
        "Portuguese",
        "Português (Brasil)",
        "en-es-it-pt",
        ("pf_dora", "pm_alex"),
        "Olá, estou ouvindo.",
        "zero um dois três quatro cinco seis sete oito nove",
        "vírgula",
        "menos",
        "mais",
    ),
    "hi": Profile(
        "Hindi",
        "हिन्दी",
        "hi-mr-ur",
        ("hf_alpha", "hm_omega"),
        "नमस्ते, मैं सुन रही हूँ।",
        "शून्य एक दो तीन चार पाँच छह सात आठ नौ",
        "दशमलव",
        "ऋण",
        "जमा",
    ),
}
SYNTH_LANG = dict(a="en-us", b="en-gb", f="fr-fr", e="es", i="it", p="pt-br", h="hi")
VOICES = {v: k for k, p in PROFILES.items() for v in p.voices}
if len(VOICES) != sum(len(p.voices) for p in PROFILES.values()):
    raise ValueError("ambiguous voice")
_active = contextvars.ContextVar("voice", default="ff_siwis")


def voice():
    return _active.get()


def lang():
    return VOICES[voice()]


def profile():
    return PROFILES[lang()]


@contextmanager
def use(selected):
    if selected not in VOICES:
        raise ValueError("unknown voice")
    token = _active.set(selected)
    try:
        yield profile()
    finally:
        _active.reset(token)


def ui_locale():
    return "fr" if lang() == "fr" else "en"


def catalog():
    global _dictionary
    if _dictionary is None:
        _dictionary = json.loads((BASE / "phrases.json").read_text(encoding="utf-8"))
    return _dictionary


_dictionary = None


def tr(phrase):
    """Call only with a static label. Do not translate data, file names or model output."""
    if lang() == "fr":
        return phrase
    return catalog()[phrase][lang()]


def tool_label(label):
    key, sep, data = label.partition(" · ")
    return (tr(key) if key in catalog() else key) + sep + data


def normalized(text):
    import unicodedata

    plain = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    # Fold diacritics on Latin letters but keep vowels and conjuncts in Hindi.
    return " ".join(
        "".join(
            c
            if c.isalnum() or "\u0900" <= c <= "\u0963"
            else ""
            if unicodedata.category(c) == "Mn"
            else " "
            for c in plain
        ).split()
    )


def deny_choices(s):
    return re.search(
        r"\b(non|pas|sauf|ni|jamais|aucun|aucune|no|not|never|neither|except|don t|sin|menos|excepto|nunca|senza|nessuno|tranne|nao|nenhum|sem|exceto|मत|नहीं)\b",
        s,
    )


ENDINGS = {
    "en": r"i want to|could you|i’d like|i would like|and then|because|if|so that|but|the|a|an|you|to|of|for|in the|and|or|with|on the|um|uh",
    "es": r"quiero que|y|de|al|la|un|el|que|con|para|porque|o|primero quiero|pero",
    "it": r"voglio che|e|di|il|che|la|una|perche|per|con|ma|o",
    "pt": r"e|que|quero que|com|para|porque|do|de|uma|mas|ou",
    "hi": r"मैं चाहता हूँ कि|लेकिन|मुझे|और|फिर|क्योंकि|अगर|या",
}
CANCEL = {
    "en": r"(?:please )?(?:stop|cancel|abort) (?:the |this |my |your )?(?:(?:current|running) )?(?:task|job|command|operation|work|process)(?: now| please)?",
    "es": r"(?:por favor )?(?:cancela|deten|para) (?:la tarea|el trabajo|el comando)(?: actual| en curso)?",
    "it": r"(?:annulla|interrompi|ferma) (?:il lavoro|il comando|il compito|la richiesta)(?: in corso)?",
    "pt": r"(?:cancele|pare|interrompa) (?:a tarefa|o trabalho|o comando)(?: atual| em andamento)?",
    "hi": r"(?:यह |इस |मौजूदा )?(?:काम|कार्य|कमांड)(?: को)? (?:रोक दो|बंद करो|रद्द करो)",
}
YES = {
    "fr": ("oui", "oui annule", "je confirme", "oui je confirme", "oui la tache", "annule tout"),
    "en": ("yes", "yes cancel", "yes cancel it", "yes i confirm", "yes stop the task"),
    "it": ("si", "si annulla", "confermo"),
    "es": ("si", "si cancela", "confirmo"),
    "pt": ("sim", "sim cancele", "confirmo"),
    "hi": ("हाँ", "हाँ रद्द करो"),
}
# Short replies that could refer to a pending prompt. These are never
# sufficient to cancel work, grant permission or schedule a new task.
ASSENT = {
    "fr": ("vas y", "oui vas y", "vas y je confirme", "oui c est bon", "oui ok", "d accord"),
    "en": ("go ahead", "yes go ahead", "go ahead i confirm", "yes please", "yes ok", "i confirm"),
    "es": ("adelante", "si adelante", "si por favor", "de acuerdo"),
    "pt": ("pode ir", "sim pode ir", "sim por favor", "de acordo"),
    "it": ("vai pure", "si vai pure", "si grazie", "va bene"),
    "hi": ("हाँ ठीक है", "ठीक है", "हाँ आगे बढ़ो"),
}
NO = {
    "fr": ("non", "non continue", "non non", "continue"),
    "en": ("no", "no keep going", "continue", "keep going", "no continue"),
    "es": ("no", "continua"),
    "it": ("no", "continua"),
    "pt": ("nao", "continue"),
    "hi": ("नहीं", "जारी रखो"),
}
