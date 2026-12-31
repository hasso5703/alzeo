from embedding import embed
from memory import norm
import numpy as np
from itertools import chain

# Retrieval hints only. No command, mute, cancellation or tool can execute on their basis.
groups = {
    "progress": [
        "Tu réfléchis encore ?",
        "Est-ce que tu es encore en train de réfléchir ?",
        "Tu en es où là, tu réponds ?",
        "Allô tu es toujours là ?",
        "Tu le fais en ce moment ?",
        "Tu es là ou pas ?",
        "Qu’est-ce qui se passe, ça continue ?",
        "Alors, tu réponds ?",
        "Je peux avoir un point sur ce que tu fais ?",
        "Est-ce que tu as la réponse ?",
        "Tu bloques ou tu es toujours dessus ?",
        "Tu as avancé depuis tout à l’heure ?",
        "Tu en es où ?",
        "Tu en es où exactement ?",
        "Est-ce que ça avance ?",
        "Ça avance bien ?",
        "Tu as fini ?",
        "Tu as déjà terminé le travail ?",
        "Ça donne quoi pour le moment ?",
        "Le travail est encore en cours ?",
        "Quelle est la dernière action effectuée ?",
        "Quel est l’état actuel de ta tâche ?",
        "Que fais-tu en ce moment ?",
        "Tu travailles sur quoi actuellement ?",
        "Tu peux me dire où tu en es ?",
        "Est-ce que tu bosses toujours derrière ?",
        "Est-ce que tu as terminé ou est-ce que tu es toujours en train de travailler ?",
    ],
    "identity": [
        "Qui est-ce qui me parle ?",
        "Tu es qui, exactement ?",
        "C’est toi OpenCode ou c’est quelqu’un d’autre qui répond ?",
        "Qui me parle actuellement, OpenCode ou toi ?",
        "C’est quel modèle qui répond avec la voix ?",
        "Qui es-tu et quel est ton rôle ?",
        "Qui travaille derrière pendant que tu me parles ?",
        "Qui de vous deux me répond en ce moment ?",
    ],
    "history": [
        "Peux-tu rappeler notre choix de couleur initial ?",
        "Pourquoi le test a échoué ?",
        "Quel était le nom de notre projet ?",
        "Qu’avait-on décidé la dernière fois ?",
        "Quel est le nom du fichier que tu as modifié ?",
        "Pourquoi a-t-on changé de modèle ?",
        "De quelle couleur était le ciel de notre prototype au tout début ?",
        "Est-ce que tu te souviens de notre première décision à ce sujet ?",
        "Peux-tu me rappeler ce que je t’avais dit ?",
        "Comment avais-tu nommé la première version ?",
        "Que disait le dernier résultat du terminal ?",
        "Pourquoi vous aviez abandonné cette idée ?",
        "Que s’est-il passé pendant la compaction ?",
        "Est-ce que le fichier est déjà écrit ?",
        "Tu te rappelles ce que je t’ai dit avant la compaction ?",
        "Quelle est la nouvelle couleur du menu ?",
        "Pourquoi ça ne marche pas ?",
    ],
    "chat": [
        "Combien font deux plus trois ?",
        "Comment on dit bonjour en japonais ?",
        "Quelle est la capitale du Portugal ?",
        "Tu peux me raconter une histoire ?",
        "C’est quoi un arc-en-ciel ?",
        "Ça va ?",
        "Comment tu vas ?",
        "Tu connais quelle ville en France ?",
        "À quelle heure se couche le soleil ?",
    ],
    "action": [
        "Change le décor en vert.",
        "Ne touche pas au fichier source.",
        "Lance un autre test.",
        "Peux-tu aussi changer la couleur ?",
        "Et si au lieu de rouge tu le faisais bleu ?",
        "Est-ce que tu peux modifier les paramètres ?",
        "Corrige-le et dis-moi si tu as fini.",
        "Arrête tout.",
        "Annule le travail.",
        "J’ai besoin de silence, plus un mot.",
        "Je veux entendre ta voix à nouveau.",
        "Ensuite tu feras autre chose.",
        "Tu peux aussi aller voir sur Internet ?",
        "Ouvre le navigateur, va sur le site.",
        "Ne me parle plus, mais continue d’avancer.",
        "Fais une deuxième version avec un autre nom.",
        "Ça avance ? Et ajoute une barre de titre.",
        "Tu en es où et tu peux faire le ciel rose ?",
        "Arrête de me dire où tu en es.",
        "Tu peux reformuler ça ?",
    ],
}
groups = {k: [norm(t) for t in group] for k, group in groups.items()}
bank = None


async def ready():
    global bank
    if bank is None:
        seeds = list(chain.from_iterable(groups.values()))
        vectors = [
            await embed(["query: " + t for t in seeds[i : i + 8]]) for i in range(0, len(seeds), 8)
        ]
        bank = np.concatenate(vectors)


async def scores(t):
    await ready()
    v = (await embed(["query: " + norm(t)]))[0]
    sim = bank @ v
    result = {}
    offset = 0
    for k, g in groups.items():
        result[k] = float(sim[offset : offset + len(g)].max())
        offset += len(g)
    return sorted(result.items(), key=lambda i: -i[1])


async def hint(t):
    s = await scores(t)
    (k, top), (_, nxt) = s[:2]
    n = norm(t).split()
    if (
        k == "progress"
        and (not "fais" in n or "que fais tu" in " ".join(n))
        and len(n) <= 13
        and top >= 0.928
        and top - nxt > 0.038
        and not set(n).intersection(
            [
                "et",
                "mais",
                "apres",
                "sans",
                "pourquoi",
                "comment",
                "puis",
                "ne",
                "pas",
                "discret",
                "ecris",
                "refais",
                "supprime",
                "affiche",
                "cree",
                "lance",
                "modifie",
                "ouvre",
                "mets",
                "faut",
                "attends",
                "arrete",
                "corrige",
                "silence",
                "chut",
                "muet",
                "son",
                "parle",
                "voix",
                "exact",
                "change",
                "rajoute",
                "ajoute",
                "aussi",
                "annule",
            ]
        )
    ):
        return "progress"
    if k == "identity" and top > 0.932 and top - nxt > 0.033 and len(n) <= 18:
        return k
    if k == "history" and top > 0.82 and top - nxt > 0.008:
        return k
    return "normal"
