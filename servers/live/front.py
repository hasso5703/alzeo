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
    # Technical facts about this installation only. No inference about live utilization.
    # what a person sees of it: how it works inside is said only when asked (the voice recited it at every greeting)
    return "Alzeo Live on this DGX Spark: Mistral 5 Nano runs locally on an NVIDIA GB10 with Linux ARM64. The browser provides the microphone and speaker."


async def reply(room, kind, txt):
    import spoken

    context = {"current": facts(room)}
    context["host"] = device()
    if kind == "REMEMBER":
        import side

        previous = None
        for deep in (False, True):
            rows = await room.mem.context(txt, deep)
            if rows == previous:
                break
            previous = rows
            data = room.state_card() + "\n" + side.context_for(
                {
                    "travail": room.job.record()
                    if room.job
                    else sl.tr("Je suis disponible, rien en cours."),
                    "last_completed": getattr(room, "recent_work", None),
                    "extraits": rows,
                    "signal": room.last_audio,
                    "conversation": list(room.mem.oral),
                    "mode": "oral" if room.want else "écrit",
                },
                True,
            )
            answer = await spoken.answer(room.h, data, txt)
            if not side.unknown(answer):
                return answer
        return None
    else:
        context["recent"] = list(room.mem.recent)[-3:]
    data = room.state_card() + "\n" + json.dumps(context, ensure_ascii=False)
    answer = await spoken.answer(room.h, clip(data, 3700), txt)
    if not answer or answer.strip().upper().startswith(("INCONNU", "UNKNOWN")):
        return None
    return answer
