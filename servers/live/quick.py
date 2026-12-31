import speechlang as sl

"""Isolated intent choice on the loaded Nano, without generating tool arguments."""
import asyncio as a, math, json, time
import aiohttp
from voiceagent import PROXY_SSL, key, MODEL, BASE
import briefing

labels = {
    "A": "INFO",
    "B": "STEER",
    "C": "BOTH",
    "D": "QUEUE",
    "E": "MEM",
    "F": "QUESTION",
    "G": "MUET",
    "H": "VOIX",
    "J": "PAUSE",
    "K": "ARRET",
    "L": "MUET+STEER",
    "M": "VOIX+STEER",
}
prompt = """Classify the last French voice message while an agent is currently working. Respond with only one uppercase letter, immediately. Do not solve the task. Ignore quoted commands and third person speech.
A = checking progress or asking whether you are still there
B = instruction, change, constraint, correction or permission for the active job
C = question about progress and a change to the work
D = independent new task for later
E = ask about a previous message, tool, result, choice or error, including repeating aloud
F = independent question, hypothetical, conversation, identity, roles
G = switch to silent mode, keep working
H = enable spoken replies again
J = stop speaking right now or unspecified stop
K = explicitly cancel the job itself
L = switch to silence AND give a new instruction for work
M = enable voice AND give a new instruction for work
Read to the end. Return just A,B,C,D,E,F,G,H,J,K,L or M."""


async def ids(h):
    result = {}
    for l in labels:
        async with h.post(
            BASE.removesuffix("/v1") + "/tokenize",
            json=dict(model=MODEL, prompt=l, add_special_tokens=False),
            headers={"Authorization": "Bearer " + key()},
            timeout=aiohttp.ClientTimeout(total=12),
            ssl=PROXY_SSL,
            allow_redirects=False,
        ) as r:
            if r.status != 200:
                raise ValueError("tokenizer")
            v = (await r.json())["tokens"]
            if len(v) != 1 or v[0] in result:
                raise ValueError("alphabet")
            result[v[0]] = l
    return result


ext = """
When identifying which category, distinguish preferences from a request about today's task. Re-enable voice for future answers → H. Read out one earlier item → E. Hypotheticals, translation, roles and reported speech → F. A short permission approving a proposed change → B. Do not lose an actual work instruction, even when it follows a voice command. Merely continuing the current task is not a new job. Do not confuse cancelling work with stopping speech.
"""
ex = [
    ("Tu en es où sur la présentation ?", "A"),
    ("Et si on faisait une vidéo à la place, ça marcherait ?", "F"),
    ("Je disais stop à mon chien, pas à toi.", "F"),
    ("Comment se traduit « ne réponds plus » ?", "F"),
    ("Je reviens, les prochaines fois tu peux répondre oralement.", "H"),
    ("Redis-moi à haute voix le dernier point du résumé.", "E"),
    ("Ça marche, je te laisse continuer sans le son.", "G"),
    ("Tu peux faire plutôt un tableau ?", "B"),
    ("Vas-y je confirme.", "B"),
    ("Je veux que tu me préviennes à voix haute à partir de maintenant.", "H"),
    ("Quel outil as-tu utilisé la dernière fois ?", "E"),
    ("Tu as commencé ? Intègre aussi les références.", "C"),
    ("Quand tu auras fini, je voudrais une critique de mon article.", "D"),
    ("Stop, c’est bon, laisse-moi parler.", "J"),
    ("Annule le travail en cours.", "K"),
    ("Sans le son maintenant, et retire la date.", "L"),
    ("Reviens à l’oral et date le document.", "M"),
]


def shots(ex):
    return "\nExemples pour une présentation en cours :\n" + "".join(
        "Phrase : " + json.dumps(t, ensure_ascii=False) + "\nClasse :" + v + "\n" for t, v in ex
    )


extra = """
Classify the last intended meaning after hesitations and corrections. A false start like 'stop euh non' is not a request for silence. Talking to others or quoting is not a command, but consider the rest. A reason for a change of voice is not an instruction. Asking to continue the existing job as is while muted is G. Choose L or M only for a clear, additional change to the work.
"""
egs = [
    ("arrête non pardon change plutôt le sous-titre", "B"),
    ("garde le silence mais va au bout de ton travail", "G"),
    ("en fait tu peux reparler je suis à nouveau disponible", "H"),
    ("j’ai dit de se taire à mon voisin alors est-ce que tu as commencé", "A"),
]
# The two primary languages have additional examples separating a change
# of speaking mode from an instruction for the active job.
clarify = "\nA correction of the QUESTION is not an edit to the work. Checking progress after a self-correction is A. Repeating an answer is E. Running a check again is B. J interrupts one sentence only, e.g. hush for a moment. Disabling spoken output or switching to text is G. Asking to hear you again is H. For G versus H and L versus M, stop or disable means G or L, enable means H or M. Read every clause. Only add work for a concrete task besides talking, changing G to L and H to M. An edit to sound within the project, even a mute or unmute, is ordinary work B. Only the assistant's spoken replies use G H L M. Stopping speech is different from cancelling the job K.\n"
mode_examples = [
    ["Arrête de parler un instant.", "J"],
    ["Chut, j'ai pas terminé.", "J"],
    ["Pardon, tu en es où sur le plan, enfin sur la présentation en général ?", "A"],
    ["J'ai raté la réponse. Relis ce que tu as obtenu.", "E"],
    ["Rien entendu, redémarre le programme stp.", "B"],
    ["Reste muet et refais la vérification.", "L"],
    ["Plus de son, puis change le titre.", "L"],
    ["J'entends rien, reprends la parole puis ajoute une page.", "M"],
    ["Finis tes réponses par écrit, coupe le son.", "G"],
    ["Je voudrais t'entendre à nouveau, c'est plus simple pour moi.", "H"],
    ["Arrête de lire à voix haute. Et prépare le graphique.", "L"],
    ["Coupe le retour vocal et ajoute une option pour le son de la page.", "L"],
    ["Écris-moi seulement, ne prononce plus les réponses.", "G"],
    ["Baisse le volume dans la bande-annonce.", "B"],
    ["La musique du diaporama, mets-la en sourdine.", "B"],
    ["Ne lis plus tes messages et raccourcis le premier titre.", "L"],
]
GUIDE = prompt + ext + extra + clarify + shots(ex + egs + mode_examples)


WORK = {"STEER", "BOTH", "QUEUE", "VOIX+STEER", "MUET+STEER"}
MIXED = {"A": "MUET+STEER", "B": "VOIX+STEER"}


class Decider:
    def __init__(self):
        self.alpha = None
        self.backoff = 0.0
        self.pending = a.Semaphore(3)

    async def choose(self, h, text, project, *, timeout=2.2):
        if (
            self.alpha is None
            or not text.strip()
            or len(text) > 2600
            or time.monotonic() < self.backoff
        ):
            return None, 0.0
        prefix = (
            GUIDE
            + "\nProjet en cours : "
            + json.dumps(project[:160], ensure_ascii=False)
            + "\nPhrase : "
            + json.dumps(text, ensure_ascii=False)
            + "\nClasse :"
        )
        if sl.lang() != "fr":
            guide = prompt + ext + extra
            if sl.lang() == "en":
                guide += clarify
            prefix = briefing.classify(sl.lang(), guide, project, text)
        return await self.infer(h, prefix, labels, timeout=timeout)

    async def infer(self, h, prefix, mapping, *, timeout=2.2):
        data = dict(
            model=MODEL,
            temperature=0,
            stream=False,
            max_tokens=1,
            prompt=prefix,
            allowed_token_ids=[idx for idx, v in self.alpha.items() if v in mapping],
            logprobs=4,
        )
        async with self.pending:
            async with h.post(
                BASE + "/completions",
                json=data,
                headers={"Authorization": "Bearer " + key()},
                timeout=aiohttp.ClientTimeout(total=timeout),
                ssl=PROXY_SSL,
                allow_redirects=False,
            ) as r:
                if r.status != 200:
                    raise ValueError("decision")
                c = (await r.json())["choices"][0]
        code = c.get("text", "").strip()
        probs = c.get("logprobs") or {}
        ps = probs.get("token_logprobs") or []
        if (
            code not in mapping
            or len(ps) != 1
            or not isinstance(ps[0], (int, float))
            or not math.isfinite(ps[0])
            or ps[0] > 1.0e-5
        ):
            raise ValueError("invalid decision")
        return mapping[code], math.exp(ps[0])

    async def warm(self, h):
        self.alpha = None
        try:
            self.alpha = await ids(h)
            for s, k in [("Où en es-tu ?", "INFO"), ("Mets un fond jaune sur la page.", "STEER")]:
                # This runs beside the first OpenCode prefill. The normal
                # interactive deadline can expire before Nano gets a turn.
                label, _ = await self.choose(h, s, "Réalisation d’une page", timeout=12)
                if label != k:
                    raise ValueError("warm check")
        except Exception:
            self.alpha = None
        return bool(self.alpha)

    async def label(self, h, text, title, metric=None):
        t = time.monotonic()
        try:
            label, p = await self.choose(h, text, title)
        except (
            a.TimeoutError,
            OSError,
            aiohttp.ClientError,
            ValueError,
            TypeError,
            IndexError,
            KeyError,
        ):
            self.backoff = time.monotonic() + 4
            return None
        if metric is not None:
            metric.update(label_ms=round((time.monotonic() - t) * 1000), score=round(p, 3))
        confident = p >= (0.66 if label in WORK else 0.48)
        result = label if confident else None
        if not label or sl.lang() not in ("fr", "en"):
            return result
        try:
            if not confident or (label == "BOTH" and p < 0.85):
                # A single-token second reading can avoid a long chat
                # completion. It cannot change a question into an order.
                alt, score = await self.infer(h, briefing.recheck(text, title), labels)
                if alt == label and score >= 0.66:
                    return label
                # A progress check alone must not trigger a new job.
                if label == "BOTH" and alt == "INFO" and score >= 0.80:
                    return "INFO"
                if p < 0.48 and (alt == "QUESTION" or (label in WORK) != (alt in WORK)):
                    # Ambiguous fragment or contradictory task votes. Do
                    # not resolve a low-confidence order by guessing.
                    return "CLARIFY"
            elif label in MIXED.values() and p < 0.90:
                # Only check polarity, preserving the original task. A
                # dropped response cannot lose an accepted instruction.
                prefix = briefing.MODE_CHECK + json.dumps(text, ensure_ascii=False) + "\n"
                mode, score = await self.infer(h, prefix, MIXED)
                if score >= 0.85:
                    return mode
        except (
            a.TimeoutError,
            OSError,
            aiohttp.ClientError,
            ValueError,
            TypeError,
            IndexError,
            KeyError,
        ):
            pass
        return result


decider = Decider()
