"""Answers the voice gives itself, idle, on the same local Nano: effects remain owned by the agent."""

import json
from literal import clip
import speechlang as sl


def facts(room):
    job = room.job
    running = bool(job and job.running)
    answer = {
        "work": job.state()
        if job and running
        else sl.tr("Je suis disponible, rien en cours."),
        "audio": sl.tr("Je peux te répondre à voix haute. Le micro est ouvert.")
        if room.want
        else sl.tr("Je suis en mode silencieux. Le micro reste ouvert."),
        "queued": room.pending.qsize(),
    }
    if job:
        answer["latest"] = job.record()
    last = getattr(room, "last_audio", None)
    if last:
        answer["last playback signal"] = last
    if room.recent_side:
        answer["recent voice exchanges"] = room.recent_side[-2:]
    return answer


def device():
    # Technical facts about this installation, and what the assistant can do for the person; no live utilization.
    return ("Alzeo Live on this DGX Spark: Mistral 5 Nano runs locally on an NVIDIA GB10 with Linux ARM64. The browser "
            "provides the microphone and speaker. What you can do for the person: talk and answer questions; explain; "
            "write, read and edit files and code, then run and test it; run terminal commands; search and read the web; "
            "analyse documents or data; make pages, reports, tables, PDFs or presentations; keep working on a task while "
            "talking, take additions or corrections on the way, and stop at once when asked; show long results on "
            "screen and read them when asked. Everything runs on this computer. What you cannot do: see the person's "
            "screen or camera, reach their other devices, remember other sessions than this one, or delete, send, publish "
            "or buy anything without their approval on screen.")


async def reply(room, kind, txt):
    import spoken

    # the voice answers from the whole session as it went (the log, always the same beginning for the engine's cache),
    # then what is true now (the state card), then the current facts: no search, no excerpts picked for it
    context = {"current": facts(room)}
    if kind == "REMEMBER":
        import side

        data = room.log_block() + room.state_card() + "\n" + side.context_for(
            {
                "travail": room.job.record() if room.job else sl.tr("Je suis disponible, rien en cours."),
                "last_completed": getattr(room, "recent_work", None),
                "extraits": [],
                "signal": room.last_audio,
                "conversation": list(room.mem.oral),
                "mode": "oral" if room.want else "écrit",
            },
            True,
        )
        answer = await spoken.answer(room.h, data, txt)
        return None if side.unknown(answer) else answer
    data = room.log_block() + room.state_card() + "\n" + clip(json.dumps(context, ensure_ascii=False), 3700)
    answer = await spoken.answer(room.h, data, txt)
    if not answer or answer.strip().upper().startswith(("INCONNU", "UNKNOWN")):
        return None
    return answer
