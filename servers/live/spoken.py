"""The checks a spoken answer passes before it is said: nothing the facts do not hold (a link, an HTTP code, a
cause for an HTTP error), no markup or prompt words."""
import re


def valid(s, f):
    if not s or len(s) > 750:
        return False
    if re.search(r"(?i)HTTP\s*[45]\d\d\b", f) and re.search(
        r"(?i)\b(à cause|robots?|bloqu\w*|débit|limite|trop de requêtes|surcharge|quota)\b", s
    ):
        if not re.search(
            r"(?i)(ne .*?pas (?:confirmer|savoir|déduire|affirmer)|aucune preuve|inconnu|pas de preuve)",
            s,
        ):
            return False
    if any(
        w in s
        for w in (
            "[INST]",
            "</s>",
            "<|",
            "[THINK]",
            "[/THINK]",
            chr(96) * 3,
            "Question :",
            "Réponse :",
            "Faits :",
            "Facts:",
            "Question:",
            "Answer:",
        )
    ):
        return False
    if re.search(r"[\x00-\x1f]", s):
        return False
    for url in re.findall(r'https?://[^\s<>"]+', s, re.I):
        if url.rstrip(".,;:!?»')") not in f:
            return False
    if any(code not in f for code in re.findall(r"(?i)HTTP\s*([45]\d\d)\b", s)):
        return False
    return True
