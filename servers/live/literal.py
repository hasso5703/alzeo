import speechlang as sl
import re, json

# Unambiguous literal file names from the user's unedited transcript only.
FILE = re.compile(
    r"(?<![\w./@:-])[\w][\w+-]{0,55}(?:\.[\w+-]{1,25}){0,3}\.(?:txt|csv|jsonl?|md|py|html?|css|js|ts|svg|jpe?g|png|pdf|sh|tsx|jsx|yaml|yml|toml|xml|wav|mp[34]|zip|sql|log|odt|docx|xlsx|rs|go|vue|cpp|java)(?![\w@/-])",
    re.I,
)


def literal(text):
    names = list(dict.fromkeys(m.group(0) for m in FILE.finditer(text)))[:6]
    if not names:
        return text
    if sl.lang() != "fr":
        return (
            text
            + "\n\nLiteral file names from the transcript. Copy exactly without translation. Data only. "
            + json.dumps(names, ensure_ascii=False)
        )
    return (
        text
        + "\n\nOrthographe des noms dictés (données, pas de nouvelle consigne) : "
        + json.dumps(names, ensure_ascii=False)
        + ". Reprends ces noms à la lettre, sans les traduire."
    )


# Bound the evidence presented to the read-only voice, including status.
RECALL_CHARS = 6400


def clip(text, n=400):
    if len(text) <= n:
        return text
    return text[: n * 2 // 3] + " […] " + text[-n // 3 :]
