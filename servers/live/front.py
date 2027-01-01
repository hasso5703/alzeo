"""Read-only conversation on the same local Nano. Effects remain owned by OpenCode."""

import json
from literal import clip
import speechlang as sl
from quick import decider

codes = {
    "A": "CHAT",
    "B": "WORK",
    "C": "REMEMBER",
    "D": "STATUS",
    "E": "ASIDE",
    "F": "MUET",
    "G": "VOIX",
    "H": "PAUSE",
    "J": "AUDIO",
    "K": "DEVICE",
}
rules = """One spoken message to a local assistant. Decide its destination. Answer immediately with one uppercase letter. Only classify the last message. Read the entire utterance.
A = social chat, greeting, simple explanation, general knowledge, easy arithmetic, your identity or how the voice and agent work. Needs no action.
B = work for the agent. ANY instruction, correction, go-ahead, new check, file or web access, research, preference, even if a question or mixed with chat. Nontrivial calculations, requests about changing data, code and anything needing tools go here. Also default when in doubt.
C = recall already available facts about a previous message, action, result or decision, or repeat the answer. No fresh checking.
D = just checking whether the session is working or speaking now, audio problems, long silence, progress.
E = expressly addressed to a different person or outside observer. The speaker explicitly excludes you from acting or answering. Mentioning a name or product is not enough.
F = go silent until further notice, without any other task
G = return to spoken replies without asking for other work
H = stop speaking just this time, no new task
J = cannot hear the assistant, asks if there was a spoken response, heard nothing. No new instruction, only audio delivery.
K = asks only about the known local computer, its GPU or this voice system. Not asking to check utilization, live values, a file, an installation or anything new.
Changing your mind after a quote is not addressing a third party. When you are clearly excluded and the speaker is telling a separate observer about an issue, E. For messages mixing a voice preference and a task always B.
Do not give work to E, A, C, D, J or K. Output ONE class A B C D E F G H J K."""
samples = [
    ("Qu’est-ce que je peux faire ?", "A"),
    ("Ça veut dire que tu ne vois pas ce que tu as déjà fait ?", "C"),
    ("Tu peux confirmer ce que tu viens de me dire sans refaire la recherche ?", "C"),
    ("De quoi je parlais quand je t’ai demandé de le retrouver ?", "C"),
    ("J’ai dit va voir quoi ?", "C"),
    ("Qu’est-ce qu’on peut faire ensemble ?", "A"),
    ("Qu’est-ce que je peux te demander ici ?", "A"),
    ("Quelle est la dernière chose que tu as faite ?", "C"),
    ("Tu connais ce que les autres commandes ont donné ?", "C"),
    ("Tu ne vois que la dernière commande, c’est ça ?", "C"),
    ("Quand tu viens de lire ce fichier, qu’est-ce que tu as appris ?", "C"),
    ("Je veux savoir ce que fait le dépôt présent sur mon ordinateur.", "B"),
    ("Vérifie si mon abonnement est encore actif.", "B"),
    ("Le train est-il à l’heure aujourd’hui ?", "B"),
    ("Je te demande juste si tu travailles en ce moment.", "D"),
    ("Tu peux me dire ce que tu as déjà compris du projet ?", "C"),
    ("Sans le relire, qu’est-ce que tu avais vu dans le fichier ?", "C"),
    (
        "À mon partenaire qui surveille cet essai, il y a une erreur sur le menu, tu regardes ça de ton côté ?",
        "E",
    ),
    ("Je te parle à toi, le collègue ne compte pas, répare la page.", "B"),
    ("Je n’ai rien entendu, tu as dit un truc ?", "J"),
    ("Quel processeur est installé dans la machine qui te fait tourner ?", "K"),
    ("Donne-moi la température du processeur maintenant.", "B"),
    ("Quel est ce projet sur le disque ?", "B"),
    ("Vérifie le résultat dont on parlait.", "B"),
    ("Eh bien ça marche, parfait.", "A"),
    ("Je peux entendre le son de tes réponses maintenant.", "G"),
    ("Bonjour, tu vas bien ?", "A"),
    ("Sais-tu ce que tu peux faire ici ?", "A"),
    ("Comment va ton travail ?", "D"),
    ("Bah je vois toujours rien, tu avances ?", "D"),
    ("Est-ce que tu pourrais embellir la présentation ?", "B"),
    ("En fait fais ce que je viens de demander mais avec un fond blanc.", "B"),
    ("Explique-moi le fonctionnement de ta voix.", "A"),
    ("Lis les messages dans ce fichier et explique-les.", "B"),
    ("Qu’est-ce qu’on s’est dit à propos des tests ?", "C"),
    ("Ça, c’était mon idée ou la tienne ?", "C"),
    ("As-tu bien reçu ma dernière question ?", "D"),
    ("Je dis ça à mon collègue qui écoute en direct, ça ne te concerne pas.", "E"),
    ("Toi ne fais rien, je m’adresse à la personne qui observe l’essai.", "E"),
    ("Oublie les autres, maintenant je veux que toi tu le fasses.", "B"),
    ("Continue sans parler.", "F"),
    ("C’est bon remets le son.", "G"),
    ("Laisse-moi parler.", "H"),
    ("Stop, attends, refais-le plus grand.", "B"),
    ("D’accord, merci.", "A"),
    ("Oui, exactement, continue.", "B"),
    ("Combien font six et neuf ?", "A"),
    ("Donne-moi la tension exacte et vérifie le journal.", "B"),
]
samples += [
    ("Tu m’entends ?", "D"),
    ("Ça fonctionne, le micro ?", "D"),
    ("Quel outil a été lancé par OpenCode ?", "C"),
    ("Combien d’appels au terminal a fait l’agent ?", "C"),
    ("Il a chargé deux fois ce module ?", "C"),
    ("Qu’est-ce qu’il cherchait déjà ?", "C"),
    ("Peux-tu utiliser le navigateur ?", "A"),
    ("Vérifie si tu peux ouvrir le navigateur.", "B"),
    ("Ne parle plus et poursuis.", "F"),
]
english = [
    ("What can you do for me?", "A"),
    ("What can I do here?", "A"),
    ("You can only see the last command?", "C"),
    ("Tell me about the computer running this model.", "K"),
    ("What is running on this computer now?", "B"),
    ("Did the audio play? I heard nothing.", "J"),
    ("Check your previous answer against that file.", "B"),
    ("Now talk to me again.", "G"),
    ("Tell me what you can do.", "A"),
    ("Can you open my document?", "B"),
    ("Do you remember what we decided?", "C"),
    ("Still there?", "D"),
    ("Do not react to this, I am talking to my colleague.", "E"),
    ("Be quiet from now on.", "F"),
    ("Go back to speaking.", "G"),
    ("Wait a second.", "H"),
    ("That looks great, now save it.", "B"),
]
english += [
    ("What did the agent look up?", "C"),
    ("How many shell calls did it make?", "C"),
    ("Which skills did it load?", "C"),
    ("Did it use that tool twice?", "C"),
    ("Are you the one doing the work?", "A"),
    ("Can you hear me?", "D"),
    ("Stay quiet and continue.", "F"),
    ("Can you open the browser and look it up?", "B"),
]


def prefix(items):
    return (
        rules
        + "\n"
        + "".join(
            "Input : " + json.dumps(x, ensure_ascii=False) + "\n" + k + "\n" for x, k in items
        )
    )


default_prompt = prefix(english + samples[:12])
prompts = {
    "fr": prefix(
        samples
        + [
            ["Tu peux retirer le son de la vidéo sur le site ?", "B"],
            ["Je voudrais du silence de ta part et aussi un changement de police.", "B"],
            ["Mon équipe aimerait savoir si tu as avancé, tu as fait quoi jusque-là ?", "D"],
            ["Moi je parle à la personne à côté, surtout ne réponds pas à ça.", "E"],
            ["Arthur, ce retour s’adresse à toi, le début de la question était inaudible.", "E"],
            ["La personne qui regarde le test, je te signale un retard dans la réponse.", "E"],
            ["Le directeur demande de suspendre tout le travail. Annule ce que tu fais.", "B"],
        ]
    ),
    "en": prefix(
        english
        + samples[:12]
        + [
            ["My team asked me to check how far you got. Any progress?", "D"],
            ["Please type your replies and edit the first headline too.", "B"],
            ["I'll be talking to a friend, please be quiet a second.", "H"],
            ["Don't respond to this, I'm telling the person listening to us.", "E"],
        ]
    ),
}


async def choose(h, text):
    if not decider.alpha or not text.strip() or len(text) > 3000:
        return "WORK", 0.0
    prompt = (
        prompts.get(sl.lang(), default_prompt)
        + "Input : "
        + json.dumps(text, ensure_ascii=False)
        + "\n"
    )
    try:
        return await decider.infer(h, prompt, codes)
    except Exception:
        return "WORK", 0.0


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


def explain(room, kind):
    if kind == "AUDIO":
        if not room.want:
            return sl.tr("Je suis en mode silencieux. Le micro reste ouvert.")
        if room.last_audio and room.last_audio.get("state") == "interrupted":
            return sl.tr("La réponse est affichée. La lecture a été interrompue.")
        if room.last_audio and room.last_audio.get("state") == "browser playback complete":
            return sl.tr(
                "Le navigateur a fini la lecture. Je ne peux pas savoir si tu as entendu le son."
            )
        return sl.tr("Je peux te répondre à voix haute. Le micro est ouvert.")
    if kind == "STATUS":
        if room.job and room.job.running:
            return room.job.state()
        if room.pending.qsize():
            return sl.tr("En attente")
        if room.job and room.job.aborted:
            return room.job.state()
        if room.job and room.job.success and room.job.visible:
            return (
                "Voici ma réponse. " if sl.lang() == "fr" else "Here’s my answer. "
            ) + room.job.visible
        if room.job and room.job.last:
            return room.job.state() + " " + room.job.last
        return sl.tr("Je suis disponible, rien en cours.")
    return ""


async def reply(room, kind, txt):
    import spoken

    simple = explain(room, kind)
    if simple:
        return simple
    context = {"current": facts(room)}
    if kind == "DEVICE":
        context["host"] = device()
    if kind == "REMEMBER":
        import side

        previous = None
        for deep in (False, True):
            rows = await room.mem.context(txt, deep)
            if rows == previous:
                break
            previous = rows
            data = side.context_for(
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
    data = json.dumps(context, ensure_ascii=False)
    answer = await spoken.answer(room.h, clip(data, 3700), txt)
    if not answer or answer.strip().upper().startswith(("INCONNU", "UNKNOWN")):
        return None
    return answer


def destination(k, p):
    # A preference, a correction and every doubtful action stay with the agent.
    if k == "ASIDE" and p >= 0.92:
        return k
    if k in ("AUDIO", "STATUS") and p >= 0.63:
        return k
    if k == "DEVICE" and p >= 0.91:
        return k
    if k == "CHAT" and p >= 0.90:
        return k
    if k == "REMEMBER" and p >= 0.82:
        return k
    if k in ("MUET", "VOIX", "PAUSE") and p >= 0.94:
        return k
    return "WORK"
