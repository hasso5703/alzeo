"""Static instructions. The user utterance is kept separate and verbatim."""

import json
import re
from pathlib import Path
import speechlang as sl

EXAMPLES = json.loads(Path(__file__).with_name("speaker-samples.json").read_text(encoding="utf-8"))


def speak_in(lang):
    profile = sl.PROFILES[lang]
    language = "Brazilian Portuguese" if lang == "pt" else profile.name
    return f"Speak natural {language}. Write your entire answer in {language} unless the user specifically asks for another language. Preserve exact file names, URLs and quoted data."


def project(system):
    """Keep instructions, environment and the client's other system content.
    Skill names are already listed by the voice prompt. Full skill descriptions
    can account for almost the entire prefill and are read on demand via skill.
    """
    left, start, rest = system.partition("<available_skills>")
    if not start or system.count(start) != 1 or rest.count("</available_skills>") != 1:
        return system
    _, _, right = rest.partition("</available_skills>")
    return left + right


def env(system):
    """Where and when OpenCode runs, as it says it in its own system prompt: its <env> block and today's date. The
    default room replaces OpenCode's instructions, not these facts (without them it searched its folder and the date)."""
    block = re.search(r"<env>.*?</env>", system, re.S)
    date = re.search(r"^Today.s date(?: is now)?: .+$", system, re.M)
    parts = [block.group(0)] if block else []
    if date and not (block and block.start() <= date.start() < block.end()):
        parts.append(date.group(0))
    return "\n".join(parts)


def where(lang, repo):
    """Where Alzeo's own code is, Live included: asked about Alzeo, OpenCode once searched the home folder for it."""
    if lang == "fr":
        return f"Le code d’Alzeo, Live compris, est dans {repo}."
    return f"Alzeo’s own code, Live included, is in {repo}."


def worker(lang, system):
    """The agent's voice-room instructions (voiceagent.SYS, one English text) in the person's language."""
    speak = speak_in(lang) + (" Address the person as «tu»." if lang == "fr" else "")
    return system.replace("{speak}", speak)

