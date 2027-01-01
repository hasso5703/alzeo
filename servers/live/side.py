"""The relay's no-evidence token, which must never reach the speaker."""
import re


def unknown(text):
    """The internal no-evidence token must never reach the speaker."""
    value = (text or "").strip().strip(' .*"\n\x60').upper()
    return not value or bool(re.match(r"^(?:UNKNOWN|INCONNU)(?:$|\s*[:.,!?*-])", value))


async def compose(h, text, obs, kind, metric=None):
    """The relay's spoken answer while the agent works (a question, the state of the work, the past, a promise): (kind,
    answer). The relay has already decided; nothing here can send work or stop it."""
    if obs.get("reading"):
        await obs["reading"]()  # read-only: the next correction may go through meanwhile
    cue = obs.get("lookup") if kind == "MEM" else obs.get("aside") if kind == "QUESTION" else None
    if cue:
        cue()
    answer = await obs["say"](metric)
    if not answer:
        return ("INCONNU", "") if kind in ("QUESTION", "MEM") else (kind, "")
    return ("DETAIL" if kind == "MEM" else kind), answer
