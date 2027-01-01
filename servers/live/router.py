"""The relay: what to do with what the person just said, and what to say, read by the model from the whole session.

One prompt, built so that the engine reuses its beginning call after call (its prefix cache): the instructions and
the examples (fixed for the session), the session log (it only grows at its end), then what is true now (the state
card) and the sentence. The model writes one letter from a closed set (quick.decider: nothing else can come out, with
its probability). When the letter is an answer, it goes on writing that answer on the same prompt, so the second
request only computes the new tokens. The code acts on the letter: it never reads the meaning of the words itself.
"""

import asyncio as a
import json
import time

import speechlang as sl
from quick import decider

LETTERS = {
    "A": "TALK",
    "B": "WORK",
    "C": "ADD",
    "D": "STATUS",
    "E": "RECALL",
    "F": "MUTE",
    "G": "UNMUTE",
    "H": "STOP",
    "J": "UNFINISHED",
    "K": "NOTHING",
    "L": "NOTIFY",
    "M": "READ",
}
SAYS = ("TALK", "STATUS", "RECALL", "NOTIFY")  # the letters the relay answers itself, on the same prompt

CHOOSE = """You are Alzeo Live, the voice assistant the person talks to on their DGX Spark. You talk with them; your agent, OpenCode, does the work on the computer (files, code, terminal, web). For them there is one assistant, you: speak of the work in the first person. Each turn shows the session so far, what is true now, and what the person just said, from speech recognition (a word can be wrong).

Choose one letter:
A  TALK        you answer it yourself: conversation, thanks, a question, knowledge, advice, the time, what you can do
B  WORK        a new task for the computer: create, change, read, search, check, run, or what needs computing or live facts; while a task runs, a separate task for after it
C  ADD         a change, a detail, a go-ahead or an answer for the task that runs, "stop doing X" included
D  STATUS      how the work is going
E  RECALL      what was said, shown or done earlier in the session
F  MUTE        text only from now on
G  UNMUTE      speak aloud again
H  STOP        stop the work or the talking: stop, wait, cancel, drop it, hush
J  UNFINISHED  the sentence stops before its end, or is only a connector ("alors", "so")
K  NOTHING     not for you: said to someone else (a family member, a first name), a noise, or a lone "ok" or "yeah"; a question or a remark to you is never K, even in slang or with a nickname ("gros", "frère", "mec", "bro")
L  NOTIFY      tell them later, when it is done
M  READ        read aloud in full what you showed or cut short

Read the sentence with the session: a short follow-up continues the last exchange (A); a yes or a no answers the last question asked; after a stop, "resume" asks for the stopped task again (B); a stop that names a task already finished is A; "OpenCode, ..." is said to you. When unsure between answering and silence, answer."""
SAY = """After A, D, E or L, write "You say:" and what you say aloud, on one line: one or two short sentences in plain words (no lists, code, paths or links), only what you know from the session and what is true now. Never invent a duration, a number, a cause or a result, and never promise what no one will do (you cannot wait or act later by yourself). Do not repeat what you already said. Mention your agent or how you work only when asked how you work. If you do not know, write UNKNOWN. {speak}"""
RULES = CHOOSE + "\n\n" + SAY
# Below it, the letter is read again after the model's own reasoning. Measured on the bench of real sentences
# (banc-relais.py, three runs of 119): 353 of 357 right on the instant read alone, 356 at 0.6 with 10 % of them read
# again (about 2 s), 355 at 0.4 and 0.5, 354 at 0.7.
DOUBT = 0.6

SPEAK = {"fr": "Answer in natural spoken French and address the person as «tu».",
         "pt": "Answer in natural spoken Brazilian Portuguese."}
IDLE = "Working: no, nothing is running now."
NOTHING_YET = "nothing yet."


def working(request, doing, seconds=40):
    return f"Working: yes, for {seconds} seconds, on the request «{request}».\nRight now: {doing}\nRemaining time: unknown."


# Varied subjects on purpose: a small model copies the subjects of its examples. (session, now, sentence, letter,
# answer); an empty session or state stands for the start of a session with nothing running.
FR_W = working("Prépare une affiche pour la fête des voisins", "J’écris affiche.html.")
FR_GIFTS = ('Person: "Fais-moi une liste de trois idées de cadeaux."\n'
            'Agent steps for «Fais-moi une liste de trois idées de cadeaux»: wrote cadeaux.txt.\n'
            'You (the agent\'s final answer): "J’ai écrit cadeaux.txt avec trois idées : un livre, une plante et un jeu."')
EN_W = working("Make a poster for the street party", "I'm writing poster.html.")
ES_W = working("Prepara un cartel para la fiesta", "Escribo cartel.html.")
IT_W = working("Prepara un manifesto per la festa", "Scrivo manifesto.html.")
PT_W = working("Faz um cartaz para a festa", "Estou escrevendo cartaz.html.")
HI_W = working("त्योहार के लिए पोस्टर बनाओ", "मैं poster.html लिख रहा हूँ।")
EXAMPLES = {
    "fr": [
        ("", "", "Salut, ça va ?", "A", "Ça va bien, merci ! Qu’est-ce que je peux faire pour toi ?"),
        ("", "", "Merci beaucoup, c’est parfait.", "A", "Avec plaisir."),
        ("", "", "C’est quoi une comète ?", "A",
         "Un petit corps de glace et de poussière. Près du Soleil, il peut former une longue traînée lumineuse."),
        ("", "Time: 14:05, Friday 1 January 2027.\n" + IDLE, "Il est quelle heure ?", "A", "Il est quatorze heures cinq."),
        ("", "", "Tu es qui ?", "A", "Ton assistant vocal sur ce DGX Spark. Dis-moi ce que tu veux faire."),
        ("", "", "Raconte-moi une histoire de dragon.", "A",
         "Il était une fois un petit dragon qui avait peur de son propre feu. Un soir d’hiver, sa flamme sauva son village "
         "du froid, et il ne la cacha plus jamais."),
        ("", "", "Comment tu fonctionnes ?", "A",
         "Une voix rapide te répond tout de suite, pendant qu’un agent, OpenCode, fait le travail sur ce DGX Spark. "
         "Les deux utilisent Mistral 5 Nano en local."),
        ("", "", "Crée un fichier courses.txt avec du pain et du lait.", "B", None),
        ("", "", "Cherche la météo de demain à Lyon.", "B", None),
        ("", "", "Tu peux regarder ce qu’il y a dans le dossier photos ?", "B", None),
        ("", "", "Alors euh je voudrais que tu", "J", None),
        ("", "", "Alors euh je voudrais que tu euh que tu ranges le dossier photos par année.", "B", None),
        ("", "", "OpenCode, range le dossier téléchargements.", "B", None),
        ("", "", "Ouais.", "K", None),
        ("", "", "Chérie, tu as vu mes clés ?", "K", None),
        ("", "", "Eh frère, tu dors ou quoi ?", "A", "Non, je suis là ! Qu’est-ce que je peux faire pour toi ?"),
        ('Person: "Ouvre le dossier musique."\nYou (the agent\'s final answer): "Le dossier musique est vide."', "",
         "Mec, c’est quoi ce bazar ?", "A", "Le dossier musique est vide, je n’y ai rien trouvé. Tu veux que je cherche ailleurs ?"),
        ('Person: "Qu’est-ce que tu peux faire ?"\nYou: "Je peux lire et écrire des fichiers, lancer des commandes et chercher sur le web."',
         "", "Et à part ça ?", "A",
         "Je peux aussi écrire du code et le tester, analyser un document, ou te préparer une page, un tableau ou une présentation."),
        ('Person: "Quelle ville me conseilles-tu pour un week-end ?"\nYou: "Lisbonne, au printemps."', "", "Pourquoi ?", "A",
         "Il y fait doux, la ville se visite bien à pied et on y mange très bien."),
        ("", FR_W, "Tu en es où ?", "D", "J’écris la page de l’affiche pour la fête des voisins, ce n’est pas encore fini."),
        ("", FR_W, "Ça va prendre combien de temps ?", "D", "Je ne sais pas encore : j’écris toujours la page de l’affiche."),
        ("", FR_W, "Tu connais un bon restaurant à Paris ?", "A", "Je peux t’en chercher un sur le web après l’affiche, si tu veux."),
        ("", FR_W, "Ajoute aussi la date en bas.", "C", None),
        ("", FR_W, "Non, en fait, mets le titre en bleu.", "C", None),
        ("", FR_W, "Arrête de mettre des étoiles partout.", "C", None),
        ("", FR_W, "Après ça, écris-moi un poème sur la mer.", "B", None),
        ("", FR_W, "Attends, attends.", "H", None),
        ("", FR_W, "Non, laisse tomber, arrête tout.", "H", None),
        ("", "", "Stop.", "H", None),
        ("", "", "Chut.", "H", None),
        ("", FR_W, "Arrête-toi, c’est bon.", "H", None),
        ('Person: "Écris une chanson de dix couplets dans chanson.txt."\n'
         "Stopped at the person's request: «Écris une chanson de dix couplets dans chanson.txt».",
         IDLE + "\nStopped at the person's request: «Écris une chanson de dix couplets dans chanson.txt».", "Reprends.", "B", None),
        ("", FR_W, "Préviens-moi quand l’affiche est prête.", "L", "D’accord, je te préviens dès que l’affiche est prête."),
        ("", FR_W + "\nFinished: «Crée un fichier liste.txt avec trois idées», with the answer «J’ai créé liste.txt.».",
         "Arrête le fichier liste.", "A", "Celui-là était déjà terminé. Je continue l’affiche."),
        ("", FR_W, "Ouais.", "K", None),
        ("", FR_W, "Et aussi le", "J", None),
        ("", FR_W, "Bon, je te raconte ma soirée. Hier on est allés au cinéma avec Léa. Et après,", "J", None),
        ("", FR_W, "Chut, continue sans parler.", "F", None),
        ("", FR_W, "Arrête de parler, écris-moi seulement.", "F", None),
        ("", FR_W, "Crée aussi un fichier notes.txt, mais sans le son.", "B", None),
        ("", "", "Tu peux reparler à voix haute.", "G", None),
        ('Person: "Prépare une affiche pour la fête des voisins."', FR_W + "\nThe agent just asked: «Je mets le titre en bleu ?»",
         "Oui.", "C", None),
        ('Person: "Explique-moi le moteur à quatre temps."\n'
         'You: "Il aspire, comprime, brûle puis évacue les gaz. La suite est à l’écran. Tu veux que je la lise ?"',
         "", "Oui.", "M", None),
        ("", "", "Lis-moi toute la liste.", "M", None),
        (FR_GIFTS, "", "Qu’est-ce que tu as fait ?", "E", "J’ai écrit cadeaux.txt avec trois idées : un livre, une plante et un jeu."),
        (FR_GIFTS, "", "Il est où, le fichier ?", "E", "C’est cadeaux.txt, le fichier que je viens de créer avec les trois idées."),
        ('Person: "Lis le fichier rapport.txt."\nAgent steps for «Lis le fichier rapport.txt»: failed: read rapport.txt.\n'
         'Ended without a confirmed result: «Lis le fichier rapport.txt».', "", "C’est bon, tu l’as lu ?", "D",
         "Non, je n’ai pas réussi à lire rapport.txt. Tu me donnes le bon emplacement ?"),
        ("", working("Compte les lignes du journal", "La commande est toujours en cours.", 20),
         "Quelle commande t’a donné ce chiffre ?", "E", "UNKNOWN"),
    ],
    "en": [
        ("", "", "Hey, how are you?", "A", "I'm good, thanks! What can I do for you?"),
        ("", "", "Thank you so much.", "A", "You're welcome!"),
        ("", "", "Who am I talking to?", "A", "Your voice assistant on this DGX Spark. Tell me what you'd like to do."),
        ("", "", "Why is the sky blue?", "A",
         "Air scatters blue light from the Sun much more than red light, so the sky looks blue from everywhere."),
        ("", "", "Make a file called groceries.txt with bread and milk.", "B", None),
        ("", "", "Look up tomorrow's weather in Boston.", "B", None),
        ("", "", "So um I'd like you to", "J", None),
        ("", "", "Yeah.", "K", None),
        ("", "", "Honey, have you seen my keys?", "K", None),
        ("", EN_W, "Mom, where did you put my shoes?", "K", None),
        ("", "", "Yo dude, what's going on?", "A", "All good, I'm listening. What would you like me to do?"),
        ('Person: "What can you do?"\nYou: "I can read and write files, run commands and search the web."', "",
         "And apart from that?", "A", "I can also write and test code, analyse a document, or make you a page, a table or a slide deck."),
        ("", EN_W, "How far along are you?", "D", "I'm writing the poster page for the street party; it isn't finished yet."),
        ("", EN_W, "Also put the date at the bottom.", "C", None),
        ("", EN_W, "Stop adding stars everywhere.", "C", None),
        ("", EN_W, "After that, write me a poem about the sea.", "B", None),
        ("", EN_W, "Okay stop, drop it.", "H", None),
        ("", EN_W, "Stop, that's enough.", "H", None),
        ("", "", "OpenCode, sort the downloads folder by date.", "B", None),
        ("", EN_W, "Let me know when the poster is ready.", "L", "Sure, I'll tell you as soon as the poster is ready."),
        ("", EN_W, "Stop talking, just write.", "F", None),
        ('Person: "Make a poster for the street party."', EN_W + "\nThe agent just asked: «Shall I make the title blue?»",
         "Yes.", "C", None),
        ('Person: "Make a list of three gift ideas."\nAgent steps for «Make a list of three gift ideas»: wrote gifts.txt.\n'
         'You (the agent\'s final answer): "I wrote gifts.txt with three ideas: a book, a plant and a game."', "",
         "Where's the file?", "E", "It's gifts.txt, the file I just made with the three ideas."),
        ("", "", "Read me the whole list.", "M", None),
    ],
    "es": [
        ("", "", "Hola, ¿qué tal?", "A", "¡Bien, gracias! ¿Qué puedo hacer por ti?"),
        ("", "", "Crea un archivo compras.txt con pan y leche.", "B", None),
        ("", "", "Quiero que", "J", None),
        ("", "", "Vale.", "K", None),
        ("", ES_W, "¿Cómo vas?", "D", "Estoy escribiendo la página del cartel para la fiesta; todavía no está terminada."),
        ("", ES_W, "Pon también la fecha abajo.", "C", None),
        ("", ES_W, "Para, déjalo.", "H", None),
        ("", ES_W, "Avísame cuando esté listo.", "L", "De acuerdo, te aviso en cuanto el cartel esté listo."),
        ("", "", "Contéstame solo por escrito.", "F", None),
        ("", "", "Léeme toda la lista.", "M", None),
    ],
    "it": [
        ("", "", "Ciao, come va?", "A", "Bene, grazie! Cosa posso fare per te?"),
        ("", "", "Crea un file spesa.txt con pane e latte.", "B", None),
        ("", "", "Vorrei che tu", "J", None),
        ("", "", "Va bene.", "K", None),
        ("", IT_W, "A che punto sei?", "D", "Sto scrivendo la pagina del manifesto per la festa; non è ancora finita."),
        ("", IT_W, "Aggiungi anche la data in basso.", "C", None),
        ("", IT_W, "Fermati, lascia perdere.", "H", None),
        ("", IT_W, "Avvisami quando è pronto.", "L", "D'accordo, ti avviso appena il manifesto è pronto."),
        ("", "", "Rispondimi solo per iscritto.", "F", None),
        ("", "", "Leggimi tutta la lista.", "M", None),
    ],
    "pt": [
        ("", "", "Oi, tudo bem?", "A", "Tudo ótimo, obrigado! O que posso fazer por você?"),
        ("", "", "Cria um arquivo compras.txt com pão e leite.", "B", None),
        ("", "", "Eu queria que você", "J", None),
        ("", "", "Beleza.", "K", None),
        ("", PT_W, "Como está indo?", "D", "Estou escrevendo a página do cartaz para a festa; ainda não terminei."),
        ("", PT_W, "Coloca também a data embaixo.", "C", None),
        ("", PT_W, "Para, deixa pra lá.", "H", None),
        ("", PT_W, "Me avisa quando estiver pronto.", "L", "Combinado, eu te aviso assim que o cartaz estiver pronto."),
        ("", "", "Me responde só por escrito.", "F", None),
        ("", "", "Lê a lista toda pra mim.", "M", None),
    ],
    "hi": [
        ("", "", "नमस्ते, कैसे हो?", "A", "मैं ठीक हूँ, धन्यवाद! बताइए, मैं आपके लिए क्या करूँ?"),
        ("", "", "सामान.txt नाम की फ़ाइल बनाओ जिसमें ब्रेड और दूध हो।", "B", None),
        ("", "", "मैं चाहता हूँ कि तुम", "J", None),
        ("", "", "ठीक है।", "K", None),
        ("", HI_W, "कहाँ तक पहुँचे?", "D", "मैं त्योहार के पोस्टर का पेज लिख रहा हूँ, अभी पूरा नहीं हुआ है।"),
        ("", HI_W, "नीचे तारीख भी जोड़ दो।", "C", None),
        ("", HI_W, "रुको, रहने दो।", "H", None),
        ("", HI_W, "तैयार होने पर मुझे बताना।", "L", "ठीक है, पोस्टर तैयार होते ही मैं आपको बता दूँगा।"),
        ("", "", "अब से सिर्फ़ लिखकर जवाब दो।", "F", None),
        ("", "", "पूरी सूची पढ़कर सुनाओ।", "M", None),
    ],
}


def speak(lang):
    """The language line of the rules: the one thing in them that depends on the person."""
    return SPEAK.get(lang) or f"Answer in natural spoken {sl.PROFILES[lang].name}."


def turn(session, now, text):
    """One turn as the model reads it, in the examples and for real."""
    return ("Session, oldest first:\n" + (session or NOTHING_YET) + "\nNow:\n" + (now or IDLE) + "\nPerson: "
            + json.dumps(text, ensure_ascii=False) + "\n")


def head(lang):
    """What never changes in a session: the instructions and the examples, in the person's language."""
    shots = EXAMPLES.get(lang, []) + ([] if lang in ("fr", "en") else EXAMPLES["en"])
    body = "\n".join(turn(s, n, t) + k + "\n" + ("You say: " + r + "\n" if r else "") for s, n, t, k, r in shots)
    return RULES.format(speak=speak(lang)) + "\n\nExamples\n\n" + body + "\nEnd of the examples. The real session follows.\n\n"


HEADS = {}


def prompt(lang, log, card, text, notes=()):
    """The whole prompt, ending where the model writes its letter, and the real part alone (what the answer's checks
    compare with). The log comes before the card: it only grows at its end, so its beginning stays in the cache."""
    if lang not in HEADS:
        HEADS[lang] = head(lang)
    real = turn("\n".join(log), "\n".join([card or IDLE, *notes]), text)
    return HEADS[lang] + real, real


async def route(h, text, log, card, notes=(), seen=None):
    """(label, probability of the instant read), or (None, 0.0) when the model cannot be asked (the caller falls
    back). An unsure instant read is read again after the model's own reasoning; seen, when given, gets both."""
    if not decider.alpha or not text.strip() or len(text) > 3000:
        return None, 0.0
    try:
        full, real = prompt(sl.lang(), log, card, text, notes)
        label, p = await decider.infer(h, full, LETTERS, timeout=8)
    except Exception:
        return None, 0.0
    if p < DOUBT:
        if seen is not None and seen.get("thinking"):
            await seen["thinking"]()  # the page can tell the person a moment of thought is coming
        thought = await rethink(h, real)
        if seen is not None:
            seen.update(first=label, thought=thought)
        label = thought or label
    return label, p


async def rethink(h, real, timeout=10.0):
    """The letter after the model's own reasoning (low effort, a second or two), for a sentence the instant read was
    unsure of; None when it cannot be had. Nothing but a letter can come out of it."""
    import aiohttp
    from voiceagent import PROXY_SSL, key, MODEL, BASE

    lang = sl.lang()
    shots = EXAMPLES.get(lang, []) + ([] if lang in ("fr", "en") else EXAMPLES["en"])
    system = CHOOSE + "\n\nExamples\n\n" + "\n".join(turn(se, n, t) + k + "\n" for se, n, t, k, _ in shots)
    q = dict(model=MODEL, temperature=0, max_tokens=900, reasoning_effort="low",
             messages=[{"role": "system", "content": system},
                       {"role": "user", "content": real + "\nWhich letter? Answer with the letter only."}],
             structured_outputs={"choice": list(LETTERS)})
    try:
        async with h.post(BASE + "/chat/completions", json=q, headers={"Authorization": "Bearer " + key()},
                          timeout=aiohttp.ClientTimeout(total=timeout), ssl=PROXY_SSL, allow_redirects=False) as r:
            if r.status != 200:
                return None
            j = await r.json()
        return LETTERS.get((j["choices"][0]["message"].get("content") or "").strip())
    except (a.TimeoutError, OSError, aiohttp.ClientError, ValueError, TypeError, IndexError, KeyError):
        return None


def letter(label):
    return next(k for k, v in LETTERS.items() if v == label)


async def answer(h, full, real, label, metric=None):
    """What the relay says after its letter, on the same prompt (the engine computes only the new tokens); None when
    it cannot say it for sure (UNKNOWN, a fault, or an answer that fails the checks)."""
    import aiohttp
    import spoken
    from side import unknown
    from voiceagent import PROXY_SSL, key, MODEL, BASE

    if not full or label not in SAYS:
        return None
    t = time.monotonic()
    # min_tokens: right after "You say:" the end of text can come first (measured: one time in four in English), which
    # would leave nothing to say
    q = dict(model=MODEL, temperature=0, stream=False, max_tokens=224, min_tokens=2,
             prompt=full + letter(label) + "\nYou say:", stop=["\n"])
    try:
        async with h.post(BASE + "/completions", json=q, headers={"Authorization": "Bearer " + key()},
                          timeout=aiohttp.ClientTimeout(total=12), ssl=PROXY_SSL, allow_redirects=False) as r:
            if r.status != 200:
                return None
            result = await r.json()
        c = result["choices"][0]
        text = c["text"].strip()
        if c["finish_reason"] != "stop" or unknown(text) or not spoken.valid(text, real):
            return None
        if metric is not None:
            usage = result.get("usage") or {}
            metric.update(reply_ms=round(1000 * (time.monotonic() - t)), tokens=usage.get("prompt_tokens"),
                          out=usage.get("completion_tokens"))
        return text
    except (a.TimeoutError, OSError, aiohttp.ClientError, ValueError, TypeError, IndexError, KeyError):
        return None


def decide(label, p, working):
    """What the code does with the relay's letter. The relay saw the whole session, so its letter is taken as read;
    two guards only: without a letter (the model could not be asked) nothing is done on a guess, the person is asked
    to say it again (AGAIN), and an addition with nothing running is a new task. Any other threshold has to win on the
    bench first (banc-relais.py)."""
    if label is None:
        return "AGAIN"
    if label == "ADD" and not working:
        return "WORK"
    return label
