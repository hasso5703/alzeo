"""What to do with what the person just said: one label, read by the model, in every state and every language.

One constrained single-token read on the local Nano (quick.decider: the letters only, with their probability). The
code only acts on the label: it never reads the meaning of the words itself.
"""

import json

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

RULES = """You label what a person just said to their voice assistant, so that the assistant knows what to do with it.
The sentence comes from speech recognition: it can contain hesitations, missing words or wrong words. Read it for its intent.
The state line says whether the assistant is idle or working on a task, and what it finished or stopped before.

Labels (answer with one capital letter):
A  TALK        Conversation the assistant answers itself: greetings, thanks, small talk, general knowledge, explanations, advice, stories, the time or the date, questions about the assistant, this computer or the sound. Nothing to do on the computer.
B  WORK        A new task on the computer or the internet: create, edit, read, search, check, run, install, look up live facts. While working, a separate task for after the current one.
C  ADD         While working: a change, addition, correction, detail, permission or go-ahead for the current task.
D  STATUS      The current task: where it stands, what it is doing, whether it is finished, how long it takes, whether the assistant is still there.
E  RECALL      What was said, shown, decided or done earlier in this conversation, or a request to repeat it or read it again.
F  MUTE        Reply in text only from now on, without speaking aloud; the work goes on.
G  UNMUTE      Speak aloud again.
H  STOP        Stop: stop talking, stop the work, drop it, cancel it, wait.
J  UNFINISHED  The sentence stops before its end: only its beginning, or a filler or a connector before the real request.
K  NOTHING     Nothing to act on: a backchannel or a filler alone, a noise, words that make no sense here, or words said to someone else.
L  NOTIFY      Asks to be told when something happens or is finished.
M  READ        Asks to hear an answer in full: read it all, read the rest, read the whole list aloud.

Decision order, the first that matches wins:
1. Cut off before its end: J.
2. The state says "the agent just asked" and the sentence answers that question (yes, no, a choice): C while working, B when idle. The state says "you just asked" and the sentence answers your own question: A, or M when you offered to read the rest.
3. A backchannel, a filler, a noise, nonsense or talk to someone else: K.
4. About your voice: reply in text only from now on, even said as "stop talking, just write": F. Speak aloud again: G. Hear an answer in full: M.
5. A stop that names something already finished, not the current task: A (you say it was already done).
6. About stopping the work or the talk (stop, wait, drop it, cancel): H. But "stop doing X", which changes how the current task is done, is C.
7. Asks to be told later: L.
8. Something to do on the computer: C while working on that task, B otherwise, even when it also asks for silence. When unsure between conversation and work, choose work.
9. Otherwise: D for the current task, E for the past, A for conversation. A short follow-up to the last exchange ("and apart from that?", "why?", "and then?", "which one?") is A, never J or K."""

IDLE = "idle"

# Varied subjects on purpose: a small model copies the subjects of its examples.
EXAMPLES = {
    "fr": [
        (IDLE, "Salut, ça va ?", "A"),
        (IDLE, "Merci beaucoup, c’est parfait.", "A"),
        (IDLE, "C’est quoi une comète ?", "A"),
        (IDLE, "Explique-moi en détail comment fonctionne un moteur à quatre temps.", "A"),
        (IDLE, "Raconte-moi une histoire de pirates.", "A"),
        (IDLE, "Il est quelle heure ?", "A"),
        (IDLE, "Tu es qui, toi ?", "A"),
        (IDLE, "Crée un fichier courses.txt avec du pain et du lait.", "B"),
        (IDLE, "Cherche la météo de demain à Lyon.", "B"),
        (IDLE, "Tu peux regarder ce qu’il y a dans le dossier photos ?", "B"),
        (IDLE, "Qu’est-ce qu’on s’est dit sur le budget tout à l’heure ?", "E"),
        (IDLE, "Tu peux me relire ta dernière réponse ?", "E"),
        (IDLE, "Alors euh", "J"),
        (IDLE, "Alors euh je voudrais que tu euh que tu ranges le dossier photos par année.", "B"),
        (IDLE, "Je voudrais que tu", "J"),
        (IDLE, "Comment dire", "J"),
        (IDLE, "Ouais.", "K"),
        (IDLE, "Hmm.", "K"),
        (IDLE, "What.", "K"),
        (IDLE, "Chérie, tu as vu mes clés ?", "K"),
        (IDLE, "Stop, laisse tomber.", "H"),
        (IDLE, "Parle-moi seulement par écrit maintenant.", "F"),
        (IDLE, "Tu peux reparler à voix haute.", "G"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Tu en es où ?", "D"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Ça va prendre combien de temps ?", "D"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Ajoute aussi la date en bas, tu vois ?", "C"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Non, en fait, mets le titre en bleu.", "C"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Vas-y, je confirme.", "C"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Arrête de mettre des étoiles partout.", "C"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Après ça, écris-moi un poème sur la mer.", "B"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Attends, attends.", "H"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Ok stop.", "H"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Non, laisse tomber, arrête tout.", "H"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Préviens-moi quand l’affiche est prête.", "L"),
        ("working on « Prépare une affiche pour la fête des voisins »; finished before: « Crée un fichier liste.txt »", "Arrête le fichier liste.", "A"),
        ("working on « Prépare une affiche pour la fête des voisins »", "OK OK.", "K"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Ouais.", "K"),
        (IDLE, "Chut.", "H"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Et aussi le", "J"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Qu’est-ce que tu viens de dire ?", "E"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Tu connais un bon restaurant à Paris ?", "A"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Chut, continue sans parler.", "F"),
        ("working on « Prépare une affiche pour la fête des voisins »; the agent just asked: « Je mets le titre en bleu ? »", "Oui.", "C"),
        ("idle; the agent just asked: « Tu veux que je fasse aussi une version imprimable ? »", "Oui, vas-y.", "B"),
        ("idle; you just asked: « Tu veux la suite ? »", "Oui.", "M"),
        ("idle; you just asked: « Tu préfères une ville au bord de la mer ? »", "Non, plutôt à la montagne.", "A"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Arrête de parler, écris-moi seulement.", "F"),
        ("working on « Prépare une affiche pour la fête des voisins »", "Crée aussi un fichier notes.txt, mais sans le son.", "B"),
        ("idle; last exchange: the person said « Qu’est-ce que tu peux faire ? », you answered « Je peux lire et écrire des fichiers et chercher sur le web. »", "Et à part ça ?", "A"),
        ("idle; last exchange: the person said « Quelle ville me conseilles-tu ? », you answered « Lisbonne, au printemps. »", "Pourquoi ?", "A"),
        (IDLE, "Lis-moi toute la liste.", "M"),
        (IDLE, "Lis la suite à voix haute.", "M"),
    ],
    "en": [
        (IDLE, "Hey, how are you?", "A"),
        (IDLE, "Thanks, that's great.", "A"),
        (IDLE, "Why is the sky blue?", "A"),
        (IDLE, "What time is it?", "A"),
        (IDLE, "Make a file called groceries.txt with bread and milk.", "B"),
        (IDLE, "Look up tomorrow's weather in Boston.", "B"),
        (IDLE, "What did we say about the budget earlier?", "E"),
        (IDLE, "So um", "J"),
        (IDLE, "I'd like you to", "J"),
        (IDLE, "Yeah.", "K"),
        (IDLE, "Honey, have you seen my keys?", "K"),
        (IDLE, "Stop, never mind.", "H"),
        (IDLE, "Just write your answers from now on.", "F"),
        ("working on “Make a poster for the street party”", "How far along are you?", "D"),
        ("working on “Make a poster for the street party”", "How long will it take?", "D"),
        ("working on “Make a poster for the street party”", "Also put the date at the bottom, you see?", "C"),
        ("working on “Make a poster for the street party”", "Actually, make the title blue.", "C"),
        ("working on “Make a poster for the street party”", "Stop adding stars everywhere.", "C"),
        ("working on “Make a poster for the street party”", "After that, write me a poem about the sea.", "B"),
        ("working on “Make a poster for the street party”", "Wait, wait.", "H"),
        ("working on “Make a poster for the street party”", "Okay stop, drop it.", "H"),
        ("working on “Make a poster for the street party”", "Let me know when the poster is ready.", "L"),
        ("working on “Make a poster for the street party”; finished before: “Create list.txt”", "Stop the list file.", "A"),
        ("working on “Make a poster for the street party”", "And also the", "J"),
        ("working on “Make a poster for the street party”", "Yeah.", "K"),
        ("working on “Make a poster for the street party”", "What did you just say?", "E"),
        ("working on “Make a poster for the street party”; the agent just asked: “Shall I make the title blue?”", "Yes.", "C"),
        ("idle; you just asked: “Do you want the rest?”", "Yes.", "M"),
        ("idle; last exchange: the person said “What can you do?”, you answered “I can read and write files and search the web.”", "And apart from that?", "A"),
        (IDLE, "Read me the whole list.", "M"),
    ],
    "es": [
        (IDLE, "Hola, ¿qué tal?", "A"),
        (IDLE, "¿Qué hora es?", "A"),
        (IDLE, "Crea un archivo compras.txt con pan y leche.", "B"),
        (IDLE, "Quiero que", "J"),
        (IDLE, "Vale.", "K"),
        ("working on «Prepara un cartel para la fiesta»", "¿Cómo vas?", "D"),
        ("working on «Prepara un cartel para la fiesta»", "Pon también la fecha abajo, ¿vale?", "C"),
        ("working on «Prepara un cartel para la fiesta»", "Para, déjalo.", "H"),
        ("working on «Prepara un cartel para la fiesta»", "Avísame cuando esté listo.", "L"),
        ("working on «Prepara un cartel para la fiesta»", "¿Qué acabas de decir?", "E"),
        ("working on «Prepara un cartel para la fiesta»", "Vale.", "K"),
        (IDLE, "Contéstame solo por escrito.", "F"),
        (IDLE, "Léeme toda la lista.", "M"),
    ],
    "it": [
        (IDLE, "Ciao, come va?", "A"),
        (IDLE, "Che ore sono?", "A"),
        (IDLE, "Crea un file spesa.txt con pane e latte.", "B"),
        (IDLE, "Vorrei che tu", "J"),
        (IDLE, "Va bene.", "K"),
        ("working on «Prepara un manifesto per la festa»", "A che punto sei?", "D"),
        ("working on «Prepara un manifesto per la festa»", "Aggiungi anche la data in basso, capisci?", "C"),
        ("working on «Prepara un manifesto per la festa»", "Fermati, lascia perdere.", "H"),
        ("working on «Prepara un manifesto per la festa»", "Avvisami quando è pronto.", "L"),
        ("working on «Prepara un manifesto per la festa»", "Cosa hai appena detto?", "E"),
        ("working on «Prepara un manifesto per la festa»", "Va bene.", "K"),
        (IDLE, "Rispondimi solo per iscritto.", "F"),
        (IDLE, "Leggimi tutta la lista.", "M"),
    ],
    "pt": [
        (IDLE, "Oi, tudo bem?", "A"),
        (IDLE, "Que horas são?", "A"),
        (IDLE, "Cria um arquivo compras.txt com pão e leite.", "B"),
        (IDLE, "Eu queria que você", "J"),
        (IDLE, "Beleza.", "K"),
        ("working on “Faz um cartaz para a festa”", "Como está indo?", "D"),
        ("working on “Faz um cartaz para a festa”", "Coloca também a data embaixo, entende?", "C"),
        ("working on “Faz um cartaz para a festa”", "Para, deixa pra lá.", "H"),
        ("working on “Faz um cartaz para a festa”", "Me avisa quando estiver pronto.", "L"),
        ("working on “Faz um cartaz para a festa”", "O que você acabou de dizer?", "E"),
        ("working on “Faz um cartaz para a festa”", "Beleza.", "K"),
        (IDLE, "Me responde só por escrito.", "F"),
        (IDLE, "Lê a lista toda pra mim.", "M"),
    ],
    "hi": [
        (IDLE, "नमस्ते, कैसे हो?", "A"),
        (IDLE, "कितने बजे हैं?", "A"),
        (IDLE, "सामान.txt नाम की फ़ाइल बनाओ जिसमें ब्रेड और दूध हो।", "B"),
        (IDLE, "मैं चाहता हूँ कि तुम", "J"),
        (IDLE, "ठीक है।", "K"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "कहाँ तक पहुँचे?", "D"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "नीचे तारीख भी जोड़ दो, समझे?", "C"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "रुको, रहने दो।", "H"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "तैयार होने पर मुझे बताना।", "L"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "तुमने अभी क्या कहा?", "E"),
        ("working on “त्योहार के लिए पोस्टर बनाओ”", "ठीक है।", "K"),
        (IDLE, "अब से सिर्फ़ लिखकर जवाब दो।", "F"),
        (IDLE, "पूरी सूची पढ़कर सुनाओ।", "M"),
    ],
}


def line(state, text):
    return "State: " + state + "\nSentence: " + json.dumps(text, ensure_ascii=False) + "\n"


def prompt(lang, state, text):
    shots = EXAMPLES.get(lang, []) + ([] if lang in ("fr", "en") else EXAMPLES["en"][:10])
    return RULES + "\n\nExamples\n" + "".join(line(s, t) + k + "\n" for s, t, k in shots) + line(state, text)


def state_line(working, finished=(), stopped=(), asked="", last=(), asked_by="agent"):
    """The assistant's state in one line, from the code's own record: what runs, what finished or stopped before, and
    the question it just asked, which a bare yes answers."""
    state = "working on " + json.dumps(working[:120], ensure_ascii=False) if working else IDLE
    if asked:
        state += ("; the agent just asked: " if asked_by == "agent" else "; you just asked: ") + json.dumps(asked[-160:], ensure_ascii=False)
    if len(last) == 2:
        state += ("; last exchange: the person said " + json.dumps(last[0][:120], ensure_ascii=False)
                  + ", you answered " + json.dumps(last[1][:120], ensure_ascii=False))
    if finished:
        state += "; finished before: " + ", ".join(json.dumps(t[:80], ensure_ascii=False) for t in finished[-2:])
    if stopped:
        state += "; stopped before: " + ", ".join(json.dumps(t[:80], ensure_ascii=False) for t in stopped[-2:])
    return state


async def route(h, text, state):
    """(label, probability), or (None, 0.0) when the model cannot be asked (the caller falls back)."""
    if not decider.alpha or not text.strip() or len(text) > 3000:
        return None, 0.0
    try:
        return await decider.infer(h, prompt(sl.lang(), state, text), LETTERS)
    except Exception:
        return None, 0.0


def decide(label, p, working):
    """What the code does with a label and its probability. Work is never lost on doubt; a doubtful read-only label
    still only answers; a doubtful fragment waits for the rest, which sends nothing; nothing is never joined."""
    if label is None:
        return "ADD" if working else "WORK"
    if label == "ADD" and not working:
        return "WORK"
    if label in ("WORK", "ADD", "NOTHING"):
        return label
    if p >= 0.55:
        return label
    if label == "UNFINISHED":
        return "UNFINISHED"
    if label == "STOP":
        return "STOP" if p >= 0.4 else "TALK"
    if label in ("MUTE", "UNMUTE", "READ"):
        return "TALK"
    if label == "TALK":
        return "ADD" if working else "WORK"
    return label
