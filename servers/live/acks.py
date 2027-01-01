"""Reflex acknowledgements: an echo of how the person ended, then what is really happening (after the delivery is
confirmed, never before). "…tu vois ?" -> "Oui, je vois, je le prends en compte.", in every language Live speaks.

The echo reads a closed set of endings ("tu vois ?", "vas-y"); any other ending gets a neutral start, so a sentence
said another way is still acknowledged. What the sentence means is never read here: the classifiers decide that.
"""

import random
import re
from collections import deque

import speechlang as sl

# how the person ended -> an echo; the last one found wins, and it must close a sentence
ECHOS = {
    "fr": [
        (r"tu (?:as|m as) (?:bien )?compris|c est (?:bien )?compris|t as compris", ["Bien compris", "Compris"]),
        (r"tu comprends", ["Oui, je comprends"]),
        (r"tu vois(?: ce que je veux dire| le truc)?", ["Oui, je vois", "Je vois"]),
        (r"d accord|ok|okay", ["D’accord", "OK"]),
        (r"s il te pla[iî]t|stp", ["Bien sûr"]),
        (r"vas y|allez|go", ["C’est parti", "Allez"]),
    ],
    "en": [
        (r"got it|understood", ["Got it"]),
        (r"you see|you know what i mean|see what i mean", ["Yes, I see", "I see"]),
        (r"you understand", ["Yes, I understand"]),
        (r"ok|okay|alright", ["OK", "Alright"]),
        (r"please", ["Sure"]),
        (r"go ahead|let s go|go", ["Let’s go", "On it"]),
    ],
    "es": [
        (r"(?:lo )?entiendes|me entiendes", ["Sí, lo entiendo"]),
        (r"(?:lo )?ves|sabes lo que quiero decir", ["Sí, lo veo", "Ya veo"]),
        (r"vale|ok|de acuerdo", ["Vale", "De acuerdo"]),
        (r"por favor", ["Claro"]),
        (r"venga|vamos|dale", ["Vamos allá", "Venga"]),
    ],
    "it": [
        (r"(?:mi )?capisci|hai capito", ["Sì, capisco", "Capito"]),
        (r"(?:lo )?vedi|sai cosa intendo", ["Sì, vedo", "Vedo"]),
        (r"va bene|ok|d accordo", ["Va bene", "D’accordo"]),
        (r"per favore", ["Certo"]),
        (r"vai|dai|andiamo", ["Si parte", "Vai"]),
    ],
    "pt": [
        (r"(?:me )?entende|entendeu", ["Sim, entendo", "Entendi"]),
        (r"(?:ta )?vendo|sabe o que eu quero dizer", ["Sim, estou vendo", "Entendo"]),
        (r"ta bom|ok|beleza|certo", ["Tá bom", "Beleza"]),
        (r"por favor", ["Claro"]),
        (r"vai|bora|vamos", ["Vamos lá", "Bora"]),
    ],
    "hi": [
        (r"समझे|समझ गए|समझ रहे हो", ["हाँ, समझ गया"]),
        (r"देख रहे हो|पता है", ["हाँ, समझ रहा हूँ"]),
        (r"ठीक है|ओके|ok", ["ठीक है"]),
        (r"प्लीज़|कृपया", ["ज़रूर"]),
        (r"चलो", ["चलिए"]),
    ],
}
NEUTRAL = {
    "fr": ["Compris", "C’est noté", "D’accord", "Entendu"],
    "en": ["Got it", "Noted", "OK", "Sure"],
    "es": ["Entendido", "Anotado", "De acuerdo", "Vale"],
    "it": ["Capito", "Preso nota", "D’accordo", "Va bene"],
    "pt": ["Entendido", "Anotado", "Certo", "Tá bom"],
    "hi": ["समझ गया", "ठीक है", "नोट कर लिया"],
}
# each action is TRUE when said: a new task accepted, or a sentence delivered to the running work (an addition or a
# correction alike: "je le prends en compte" is true for both, so nothing here guesses which it was)
ACTIONS = {
    "fr": {"nouvelle": ["je m’en occupe", "je lance ça", "je m’y mets"],
           "ajout": ["je le prends en compte", "je l’intègre", "c’est pris en compte"]},
    "en": {"nouvelle": ["I’m on it", "starting now", "I’ll get on it"],
           "ajout": ["I’ll take it into account", "I’m working it in", "it’s taken into account"]},
    "es": {"nouvelle": ["me encargo", "lo pongo en marcha", "me pongo con ello"],
           "ajout": ["lo tengo en cuenta", "lo incorporo", "queda tenido en cuenta"]},
    "it": {"nouvelle": ["me ne occupo", "lo avvio", "mi ci metto"],
           "ajout": ["ne tengo conto", "lo integro", "ne ho preso nota"]},
    "pt": {"nouvelle": ["vou cuidar disso", "já começo", "mãos à obra"],
           "ajout": ["vou levar em conta", "vou incorporar", "está anotado"]},
    "hi": {"nouvelle": ["मैं देख लेता हूँ", "मैं शुरू करता हूँ"],
           "ajout": ["मैं इसे ध्यान में रखता हूँ", "मैं इसे जोड़ लेता हूँ"]},
}
GO = {"fr": ("C’est parti", "Allez"), "en": ("Let’s go", "On it"), "es": ("Vamos allá", "Venga"),
      "it": ("Si parte", "Vai"), "pt": ("Vamos lá", "Bora"), "hi": ("चलिए",)}


def flat(text):
    return re.sub(r"[\u2019'`\u2010-\u2015-]", " ", str(text)[-400:].lower()).strip()


class Acks:
    def __init__(self, memory=4, seed=None):
        self.recent = deque(maxlen=memory)
        self.rng = random.Random(seed)

    def _pick(self, options):
        free = [o for o in options if o not in self.recent] or options
        choice = self.rng.choice(free)
        self.recent.append(choice)
        return choice

    def _echo(self, text, lang):
        tail = flat(text)[-120:]
        found = None
        for pattern, phrases in ECHOS[lang]:
            for m in re.finditer(rf"(?<![\w]){pattern}(?=\s*(?:[?.!…।]|,?\s*quoi\b|$))", tail):
                if found is None or m.start() > found[0]:
                    found = (m.start(), phrases)
        return found[1] if found else None

    def phrase(self, text, situation, lang=None):
        """The acknowledgement to say once the delivery is confirmed ("nouvelle": a new task, "ajout": a sentence for
        the running work), or None in a language with no such phrases."""
        lang = lang or sl.lang()
        if lang not in ACTIONS:
            return None
        start = self._pick(self._echo(text, lang) or NEUTRAL[lang])
        if start in GO[lang] and situation != "nouvelle":
            start = self._pick(NEUTRAL[lang])
        return f"{start}, {self._pick(ACTIONS[lang][situation])}."
