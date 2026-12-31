"""Localized spoken decimals and thousands. Leave ambiguous versions and addresses alone."""

import re

GROUP = {"en": ",", "hi": ",", "es": ".", "it": ".", "pt": "."}

_UNIT = r"(?:[nµμu]?s|ms|min|[kKMGT]i?[Bo]|[kMG]?Hz|%)"
_END = r"(?=" + _UNIT + r"(?!\w)|(?!\w|[.,\u00a0\u202f][0-9]))"
_SPACED = re.compile(
    r"(?<![\w.,\u00a0\u202f])(?<![0-9] )([+\u2212-]?)"
    r"([1-9][0-9]{0,2}(?:[ \u00a0\u202f][0-9]{3}){1,4})(?:([.,])([0-9]{1,16}))?" + _END
)
_RUN = re.compile(r"(?<![\w.,])([+\u2212-]?)([0-9]+(?:[.,][0-9]+)*)" + _END)
_AMOUNT = re.compile(r"[ \u00a0\u202f]?(?:" + _UNIT + r"|[€$£₹]|euros?|dollars?|EUR|USD)(?!\w)")
_TECH = re.compile(r"[ \u00a0\u202f]?(?:[nµμu]?s|ms|min|%)(?!\w)")
_VERSION = re.compile(r"(?i)(?<!\w)(?:version|versión|versione|versão|release|संस्करण)\s?$")


def _grouped(nums, indian):
    head, rest = nums[0], nums[1:]
    if not rest or len(nums) > 5 or head[0] == "0":
        return False
    if len(head) <= 3 and all(len(x) == 3 for x in rest):
        return True
    return indian and len(head) <= 2 and len(rest[-1]) == 3 and all(len(x) == 2 for x in rest[:-1])


def _classify(run, lang, tech):
    if len(run) > 42:
        return None
    parts = re.split(r"([.,])", run)
    nums, seps = parts[::2], parts[1::2]
    if not seps:
        return None
    indian = lang == "hi" and seps[0] == ","
    if len(set(seps)) == 2:
        if seps.count(seps[-1]) > 1 or len(nums[-1]) > 16 or not _grouped(nums[:-1], indian):
            return None
        return "".join(nums[:-1]), nums[-1], True
    if len(seps) > 1:
        if seps[0] == "." and len(nums) == 4 and all(len(x) <= 3 and int(x) <= 255 for x in nums):
            return None
        return ("".join(nums), None, True) if _grouped(nums, indian) else None
    (a, b), sep = nums, seps[0]
    if (
        sep == GROUP.get(lang)
        and len(a) <= 3
        and len(b) == 3
        and a[0] != "0"
        and not (sep == "." and tech)
    ):
        return a + b, None, True
    if len(a) > 10 or len(b) > 16:
        return None
    return a, b, False


def _say(sign, whole, frac, grouped, lang, p):
    digits = p.number.split()
    lead = (p.plus if sign == "+" else p.minus) + " " if sign else ""
    if grouped and lang == "en":
        whole = f"{int(whole):,}"
    elif len(whole) == 1:
        whole = digits[int(whole)]
    if frac is None:
        return lead + whole
    tail = frac if len(frac) == 2 and frac[0] != "0" else " ".join(digits[int(c)] for c in frac)
    return f"{lead}{whole} {p.point} {tail}"


def _gap(after):
    return " " if after[:1].isalnum() else ""


def speak_numbers(text, lang, profile):

    def spaced(m):
        sign, body, _, frac = m.groups()
        after = m.string[m.end() :]
        if " " in body and not (lang == "fr" and (frac or _AMOUNT.match(after))):
            return m.group()
        whole = re.sub(r"[ \u00a0\u202f]", "", body)
        return _say(sign, whole, frac, True, lang, profile) + _gap(after)

    def run(m):
        sign, digits = m.groups()
        after = m.string[m.end() :]
        if _VERSION.search(m.string[max(0, m.start() - 16) : m.start()]):
            return m.group()
        found = _classify(digits, lang, bool(_TECH.match(after)))
        if found is None:
            return m.group()
        return _say(sign, *found, lang, profile) + _gap(after)

    return _RUN.sub(run, _SPACED.sub(spaced, text))
