"""Convert complete text blocks and streamed deltas to short, speakable segments."""

import re
import speechlang as sl
from speechlang import tr


from spoken_numbers import speak_numbers


def speak_link(m):
    from urllib.parse import urlsplit
    from ipaddress import IPv4Address

    token = m.group()
    tail = token.rstrip(")]}».,;:!?")
    punct = token[len(tail) :]
    try:
        url = urlsplit(tail)
        host = url.hostname or ""
        # A link can carry private values. Only pronounce plain origins,
        # never login information, queries, long paths or fragments.
        if (
            url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,68}", host)
            or len(host.split(".")) > 6
        ):
            return tr("lien à l’écran") + punct
        port = url.port
        if re.fullmatch(r"[0-9.]+", host):
            host = str(IPv4Address(host))
        if not host or any(len(x) > 28 or not x for x in host.split(".")):
            return tr("lien à l’écran") + punct
        if sl.lang() not in ("fr", "en"):
            return tr("lien à l’écran") + punct
        if sl.lang() == "en":
            parts = ", dot, ".join(host.split("."))
            prefix = (
                "H T T P S" if url.scheme == "https" else "H T T P"
            ) + ", colon, slash slash, "
            suffix = ", colon, " + str(port) if port is not None else ""
            if url.path not in ("", "/"):
                suffix += ", " + tr("suite du lien à l’écran")
            return prefix + parts + suffix + punct
        parts = ", point, ".join(host.split("."))
        prefix = (
            "hache té té pé"
            + (" esse" if url.scheme == "https" else "")
            + ", deux points, slash slash, "
        )
        suffix = ", deux points, " + str(port) if port is not None else ""
        if url.path not in ("", "/"):
            suffix += ", suite du lien à l’écran"
        return prefix + parts + suffix + punct
    except (ValueError, TypeError):
        return tr("lien à l’écran") + punct


# What a voice must not read character by character (31/12/2026: a commit hash of 40 characters and whole paths were
# spoken as they came): an identifier of seven hexadecimal digits or more, letters and digits mixed, or a UUID, is said
# to be on screen; a path is said by its last name, /home/alex/project/notes.txt as notes.txt
_UUID = re.compile(r"(?<![\w-])[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?![\w-])")
_HEX = re.compile(r"(?<![\w./-])(?=[0-9a-fA-F]*[0-9])(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{7,}(?![\w-])")
_PATH = re.compile(r"(?<!\S)(?:~|\.{1,2})?/(?:[\w.@+-]+/)*([\w.@+-]+)/?(?=[\s,;:!?)»”\"]|$)")


def clean(t):
    t = re.sub(
        r"(?s)" + chr(96) + r"{3}.*?(?:" + chr(96) + r"{3}|$)",
        " " + tr("Bloc de code à l’écran.") + " ",
        t,
    )
    t = re.sub(r"https?://\S+", speak_link, t, flags=re.I)
    t = _PATH.sub(lambda m: m.group(1), t)  # a path's last name first: a folder named by an identifier goes with it
    t = _UUID.sub(tr("un identifiant à l’écran"), t)
    t = _HEX.sub(tr("un identifiant à l’écran"), t)
    t = re.sub(r"[\x00-\x1f#*_~" + chr(96) + r"]+", " ", t)
    t = speak_numbers(t, sl.lang(), sl.profile())
    t = t.replace("OpenCode", "Open Code")
    if sl.lang() == "fr":
        t = t.replace("Alzeo", "Alzéo").replace("GPU", "gé pé u")
    return " ".join(t.split())


_END = re.compile(r'[.!?…।](?:[»”"])?(?=\s|$)')
_BOUNDARY = re.compile(r"\s")
_LINK = re.compile(r"https?://", re.I)
_FENCE = chr(96) * 3


def split(t, done=False):
    """Yield unmodified slices so the caller can remove only the spoken prefix.

    Keep fenced code and links whole through the final cleaning step. An
    OpenCode delta can end halfway through a URL or a code fence.
    """
    while t:
        stop = _END.search(t, 0, min(len(t), 152))
        # Search up to the longest sentence we could emit. Avoid creating a
        # huge temporary string when streaming a long code block.
        mark = t.find(_FENCE, 0, 154)
        if mark >= 0 and not t[:mark].strip():
            close = t.find(_FENCE, mark + 3)
            if close < 0:
                if not done:
                    return
                n = len(t)
            else:
                n = close + 3
            yield t[:n]
            t = t[n:]
            continue
        elif (
            stop
            and stop.end() < 150
            and (done or stop.end() < len(t) or t.endswith(("!", "?", "।")))
        ):
            n = stop.end()
        elif len(t) > 100:
            n = max(t.rfind(x, 25, 100) for x in (", ", " ; ", " : ")) + 1
            if n <= 1:
                n = t.rfind(" ", 32, 100)
            if n < 1:
                n = 99
        elif mark > 0:
            n = mark
        elif done:
            n = len(t)
        else:
            return

        if mark > 0 and t[:mark].strip():
            n = min(n, mark)
        # Keep a question mark introducing a query with its URL. A long
        # unbroken link must not expose its query or tail as another sentence.
        if not done and n < len(t) and t[n - 1 : n + 1] == chr(96) * 2:
            n -= len(t[:n]) - len(t[:n].rstrip(chr(96)))
            if not n:
                return
        if n <= 150:
            link = _LINK.search(t, 0, n + 8)
            while link and link.start() < n:
                space = _BOUNDARY.search(t, link.end())
                if not space:
                    if not done:
                        if t[: link.start()].strip():
                            n = link.start()
                            break
                        return
                    n = len(t)
                    break
                if space.start() >= n:
                    n = space.start()
                    break
                link = _LINK.search(t, space.end(), n + 8)
        yield t[:n]
        t = t[n:]
