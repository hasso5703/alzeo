"""Interpret only final ASR messages, and compare them with our recent speech."""

import re
import speechlang as sl
from speechlang import normalized as norm


def decode_asr(answer):
    item = answer["choices"][0]
    if item.get("finish_reason") != "stop":
        return None
    raw = item["message"]["content"]
    match = re.fullmatch(r"\s*language\s*([^<\r\n]{0,80})<asr_text>(.*)", raw, re.S)
    if not match:
        return None
    language, txt = match.groups()
    if language.strip().lower() in ("", "none", "unknown", "no speech"):
        return ""
    if "<asr_text>" in txt or "<|im_" in txt:
        return None
    return re.sub(r"(?<=\w)\s*\.\s*(txt|md|json|csv|py|js)\b", r".\1", txt.strip(), flags=re.I)


def unconfirmed_noise(final, draft, stats):
    # A short vocalisation sometimes gets a foreign-script filler despite a
    # draft in the selected language. Keep digits, names in sentences, yes/no and stops.
    if sl.lang() not in ("fr", "en", "it", "es", "pt") or stats.get("segments", 1) > 1:
        return False
    if stats.get("speech", 9999) > 1250:
        return False
    word = norm(final)
    return bool(
        word and len(word) <= 4 and not re.search(r"[a-z0-9]", word) and norm(draft) != word
    )


def is_echo(text, spoken):
    word = norm(text)
    if not word or not spoken:
        return False
    # Short answers and commands during speech are important. A longer
    # match remains an echo even when it starts with "no" or "please".
    refs = [norm(t) for t in spoken[-8:]]
    if len(word.split()) < 3:
        if word in sl.YES[sl.lang()] or word in sl.NO[sl.lang()]:
            return False
        return word == refs[-1]
    return " " + word + " " in " " + " ".join(refs) + " "
