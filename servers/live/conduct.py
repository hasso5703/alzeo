import speechlang as sl
from speechlang import tr
from collections import deque
from dataclasses import dataclass, field
from ledger import Ledger
from playback import Playback, Segment
import asyncio as a, time, contextlib, re, json, os
from pathlib import Path
from memory import Memory, TOOLS, clip, safe, brief_content, tool_label, norm
from voiceaudio import action
from literal import literal
from voiceagent import ms
import front, router, side
import address
from cues import Cues, THINK_AFTER


# Work said to the relay: the relay never acts nor passes it on.
NOT_SENT = "Avec « relais », je réponds sans rien lancer. Redis-le sans « relais » pour que je le fasse."


CARD_MAX = 3400  # characters of the state card at most, the facts the voice answers from coming after it
LOG_MAX = 24000  # characters of the session log given to the voice; a longer session drops its oldest lines
# how the session log writes a sentence the relay read as one of these (the others: as said)
HEARD_AS = {"WORK": "a request for work", "ADD": "an addition to the running task", "STOP": "a stop",
            "MUTE": "asks for text only", "UNMUTE": "asks to be spoken to again", "READ": "asks to hear it in full",
            "NOTHING": "not said to you, or not finished"}
HOLD_S = 3.5  # how long an unfinished sentence waits for the rest before the model reads it again as a whole
HOLD_MAX = 12  # seconds an unfinished sentence waits at most, the person still speaking
URL = re.compile(r"(?:https?://|www\.)\S+?(?=[.,;:!?»)]*(?:\s|$))", re.I)
PATH = re.compile(r"(?<![\w.])(?:~|/(?:home|tmp|etc|usr|var|mnt|opt|root|srv))(?:/[^\s/«»\"'`]+)+")


def plain_text(text):
    """An answer as the log keeps it: code blocks become their size, the rest stays as written."""
    return re.sub(r"```.*?(?:```|$)", lambda m: f"[code, {m.group(0).count(chr(10))} lines]", str(text), flags=re.S)


def speakable(txt):
    """A link is not spelled aloud and a path is said by its last name only: the screen shows them (a closed rule)."""
    # "le lien https://…" becomes "le lien, à l’écran"; a bare link, "le lien affiché"
    out = re.sub(r"\b(lien|link|enlace|collegamento|लिंक)\s+" + URL.pattern, lambda m: m.group(1) + ", " + tr("à l’écran"),
                 str(txt), flags=re.I)
    out = URL.sub(tr("le lien affiché"), out)
    # a path between backquotes may hold spaces ("/home/x/Alzeo Live/notes.txt"): its last name only
    out = re.sub(r"`((?:~|/)[^`\n]*/)([^`/\n]+)`", r"\2", out)
    out = re.sub(r"(?:~|(?:/[^/\s]+)+)?/Alzeo Live/", "", out)  # the default work folder, with its space
    def last_name(m):
        core = m.group(0).rstrip(".,;:!?»)")
        return core.rstrip("/").rsplit("/", 1)[-1] + m.group(0)[len(core):]  # a folder ("/srv/data/reports/"): its name

    out = PATH.sub(last_name, out).replace("`", "")
    # a file's extension starts with a letter: never a date "31/12/2026" or a fraction "10/2.5" ("logs/2026/app.log")
    out = re.sub(r"(?:[\w.~-]+/)+([\w.-]+\.[^\W\d]\w{0,5})\b", r"\1", out)
    # a folder ("src/components/"): its name, when each part holds a letter and the path ends there ("oui/non" stays);
    # the lookahead keeps it linear (each part matched one way)
    out = re.sub(r"\b(?:(?=[\w.~-]*[^\W\d])[\w.~-]+/){2,}(?=[\s.,;:!?)»]|$)",
                 lambda m: m.group(0).rstrip("/").rsplit("/", 1)[-1], out)
    if out == str(txt):
        return txt
    passage = getattr(txt, "passage", None)
    return Segment(out, passage) if passage is not None else out


def assent(txt):
    """A bare answer to a question of the agent's (a permission is never one): never a new command. Avoid prefix
    checks: "yes, use blue" still has to reach the running agent."""
    s = norm(txt)
    return s in sl.YES[sl.lang()] or s in sl.ASSENT[sl.lang()]


@dataclass(eq=False)
class Job:
    id: int
    text: str
    cancel: int
    start: float
    current: dict = field(default_factory=dict)
    last: str = ""
    milestone: str = ""
    phase: str = ""
    transitions: int = 0
    version: int = 0
    visible: str = ""
    running: bool = True
    success: bool = False
    spoke: bool = False
    voice: int = 0
    tool: str = ""
    status: str = ""
    compacting: bool = False
    presented: bool = False
    announced: bool = False
    ack_allowed: bool | None = None
    cue_vote: a.Task | None = None
    aborted: bool = False
    abort_status: str = ""
    dispatched: bool = False
    received: bool = False
    calls: Ledger = field(default_factory=Ledger)
    references: tuple = ()
    previous: str = ""
    signalled: tuple = ()
    promised: bool = False  # the person asked to be told when it ends
    steps: list = field(default_factory=list)  # what the agent did in this task, in order: (label, ok)
    began: float = 0.0  # when the agent started it (it may have waited its turn before)

    corrections: deque = field(default_factory=lambda: deque(maxlen=4))

    def state(self):
        status = self._state()
        # Pair a running step with a verified previous result, never an ETA.
        if (
            self.running
            and (self.current or self.phase == "preparing")
            and not self.compacting
            and not self.presented
        ):
            if self.milestone and self.milestone not in status and self.milestone != status:
                return self.milestone + " " + status
        return status

    def _state(self):
        if self.aborted:
            return self.abort_status or tr("Aucune interruption confirmée.")
        if not self.running:
            return (
                tr("J’ai terminé.")
                if self.success
                else tr("Je n’ai pas de confirmation pour ce travail.")
            )
        if self.compacting:
            return tr("Je résume notre échange avant de continuer.")
        if self.current:
            waiting = self.calls.pending()
            if waiting:
                return waiting
            act = list(self.current.values())[-1]
            if act == "question":
                return tr("J’attends ta réponse.")
            if act == "terminal":
                return tr("La commande est toujours en cours. J’attends son résultat.")
            if act == "sous-agent":
                return tr("J’attends le retour d’une tâche lancée en parallèle.")
            if act.startswith("lecture · "):
                return tr("Je lis ") + act.split(" · ", 1)[1] + "."
            if act.startswith("écriture · "):
                return tr("J’écris ") + act.split(" · ", 1)[1] + "."
            if act == "lecture web":
                return tr("J’attends la réponse du site.")
            if act == "recherche web":
                return tr("La recherche est toujours en cours.")
            return tr("Je travaille encore dessus, pas encore de résultat.")
        if self.phase == "preparing":
            action = {
                "write": tr(
                    "Je prépare le contenu du fichier, il n’est pas encore écrit."
                ),
                "edit": tr("Je prépare la modification du fichier."),
                "shell": tr("Je prépare une commande."),
                "webfetch": tr("Je prépare la lecture de la page."),
            }.get(self.tool)
            if action:
                return action
        if self.phase == "visible" and not self.current:
            return " ".join(filter(None, (self.milestone, tr("Je rédige ma réponse."))))
        if self.milestone:
            return self.milestone + tr(" Je continue.")
        if self.phase == "reasoning" and not self.last:
            return tr("Je réfléchis à la façon de m’y prendre.")
        if self.last:
            return self.last + tr(" Je prépare la suite.")
        if self.status:
            return self.status
        return tr("Je travaille dessus, pas encore de résultat confirmé.")

    def record(self):
        return {
            "previous user question": self.previous,
            "later instructions": list(self.corrections),
            "tool_counts": self.calls.info(),
            "demande": clip(safe(self.text), 290),
            "état": self.state(),
            "actions": list(self.current.values())[-3:],
            "dernière action": self.last,
            "dernière réponse": clip(safe(self.visible), 280),
        }


class TurnOrder:
    # Preserve the order of effects. A read-only answer can release its place.
    def __init__(self, lock):
        self.lock = lock
        self.held = False

    async def __aenter__(self):
        await self.lock.acquire()
        self.held = True
        return self

    def release(self):
        if self.held:
            self.held = False
            self.lock.release()

    async def __aexit__(self, *args):
        self.release()


class Conduct:
    def setup(self):
        self.last_visible = ""  # what the task before wrote last: its question may still wait for a yes
        self.cues = Cues()
        self.synthesizing = False
        self.progress = {}
        self.searching = set()
        self.forms = []
        self.mode_id = 0
        self.audible_ids = set()
        self.mem = Memory()
        self.job = None
        self.sides = set()
        self.side_ids = set()
        self.order = a.Lock()
        self.form = None
        self.held = None  # an unfinished sentence and when it ended, waiting for the rest
        self.read_all = False  # the person asked to hear the running answer in full
        self.last_full = ""  # the last full answer, read again on "read it all"
        self.cut_full, self.cut_job, self.cut_rest = "", None, []  # the latest answer cut after two sentences
        self.finished = deque(maxlen=6)  # the last tasks, done or stopped, for the router's state
        self.log = []  # the session as it went, append-only, for the relay (log_lines): the person, the answers, the work
        self.log_start = 0  # where the relay's log begins once the session is very long
        self.files = deque(maxlen=16)  # the files the agent wrote or changed in this session
        self.actions = {}
        self.recent_side = []
        self.last_hint = -100
        self.endpoints = {}
        self.provisional = set()
        self.recognizing = False
        self.playback = Playback()
        self.awaiting = {}
        self.expired_field = None
        self.recent_work = None
        self.reference_questions = []
        self.last_audio = None
        self.last_clip = ""
        self.done_pending = None
        self.summary_seen = False

    def talking(self, sid):
        return sid == self.seq and self.want and not self.dead and not self.ws.closed

    def say_part(self, sid, seg, passage, job):
        """One sentence of the agent's message, aloud: a long message is read up to two sentences, then the screen keeps
        the rest, unless the person asked to hear it all: the assistant chooses what it reads and what it shows."""
        key = getattr(passage, "token", None) or id(passage)
        if getattr(self, "said_key", None) != key:
            self.said_key, self.said_n, self.said_cut = key, 0, False
            if getattr(self, "cut_job", None) is job:  # a new passage of the same task: the older cut is over
                self.cut_job, self.cut_rest = None, []
        if getattr(self, "read_all", False):
            self.queue_speech(sid, Segment(seg, passage), job.start)
            return
        if self.said_cut:
            self.cut_rest.append(seg)
            return
        if self.said_n >= 2:
            self.said_cut, self.cut_job, self.cut_rest = True, job, [seg]
            self.cut_full = ""  # the whole answer, once the agent finished writing it (run_one)
            self.queue_speech(sid, Segment(tr("La suite est à l’écran."), passage), job.start)
            return
        if re.search(r"[.!?…।]\W*$", seg.strip()):
            self.said_n += 1
        self.queue_speech(sid, Segment(seg, passage), job.start)

    def queue_speech(self, sid, txt, t, tag="answer"):
        txt = speakable(txt)
        if self.talking(sid) and txt.strip():
            if getattr(self, "trace_row", None):
                self.trace_row(dir="queue", id=sid, tag=tag, text=str(txt)[:240])
            self.play.put_nowait((self.epoch, sid, txt, t, tag))

    def capped(self, text):
        """An agent message as it is said: up to two sentences, then the screen keeps the rest, unless the person asked
        to hear it all; the whole of a cut message is kept for "read it all"."""
        chunks = list(self.split(text, True))
        if getattr(self, "read_all", False):
            return chunks
        said, n = [], 0
        for chunk in chunks:
            if n >= 2:
                self.cut_text = self.cut_full = text
                self.cut_job = None
                return said + [tr("La suite est à l’écran.")]
            said.append(chunk)
            if re.search(r"[.!?…।]\W*$", chunk.strip()):
                n += 1
        return said

    def deliver_deferred(self, sid, t):
        if not self.talking(sid) or not self.playback.ready():
            return False
        for item in self.playback.resume():
            # Never enqueue a second instruction or duplicate the displayed text.
            chunks = self.capped(item.text)
            if chunks:
                chunks[0] = tr("Voici ma réponse.") + " " + chunks[0]
            for chunk in chunks:
                self.queue_speech(sid, Segment(chunk, item), t)
        return True

    async def receipt(self, sid, label):
        if not hasattr(self, "labels"):
            self.labels = {}
        self.labels.pop(sid - 64, None)
        if self.labels.get(sid) == label:
            return
        self.labels[sid] = label
        await self.say("receipt", id=sid, text=label, unconfirmed=label == tr("Non confirmé"))

    async def immediate(self, sid, text, t, role="voice"):
        if text:
            await self.say("part", id=sid, text=text, role=role)
            for part in self.split(text, True) if len(text) > 120 else (text,):
                self.queue_speech(sid, part, t)

    async def mode(self, on, source):
        if source < self.mode_id:
            return False
        self.mode_id = source
        if self.want == on:
            return True
        self.want = on
        if not on:
            await self.cut()
        await self.say("mode", voice=on)
        return True

    async def final(self, sid, **info):
        if getattr(self, "labels", {}).get(sid) == tr("Réponse…"):
            await self.receipt(sid, tr("Rien lancé"))
        await self.say(
            "done",
            id=sid,
            busy=self.busy
            or not self.pending.empty()
            or any(not f.done() and f != a.current_task() for f in self.sides),
            **info,
        )

    async def prompt_field(self, job):
        f, index, values, owner = self.form
        if owner is not job:
            return
        q = f["fields"][index]
        opts = [str(x.get("label"))[:65] for x in q.get("options", [])][:5]
        text = clip(
            safe(q.get("description") or q.get("title") or tr("Quel est ton choix ?")),
            240,
        )
        if opts and not all(norm(x) in norm(text) for x in opts):
            text += " " + ", ".join(opts) + "."
        self.mem.add("question", text)
        self.form_text = text
        self.note("You (the agent's question, on screen)", text)
        await self.immediate(self.seq, text, time.monotonic(), "work")

    async def on_form(self, sid, text, t):
        f, index, values, owner = self.form
        q = f["fields"][index]
        opts = {norm(x["label"]): x["value"] for x in q.get("options") or []}
        exact = opts.get(norm(text))
        wordset = " " + norm(text) + " "
        matches = [v for k, v in opts.items() if k and " " + k + " " in wordset]
        if sl.deny_choices(wordset) and matches and exact is None:
            await self.immediate(
                sid,
                tr("Pour éviter une erreur, donne seulement le ou les choix à garder."),
                t,
            )
            await self.final(sid)
            return
        if q["type"] == "multiselect":
            answer = matches if matches else [text]
        else:
            answer = (
                exact
                if exact is not None
                else matches[0]
                if len(matches) == 1 and len(wordset.split()) <= 3 and not sl.deny_choices(wordset)
                else text
            )
        values[q["key"]] = answer
        self.mem.add("answer", text)
        owner.voice = sid
        if index + 1 < len(f["fields"]):
            self.form = (f, index + 1, values, owner)
            if self.ag.presented.get(f["id"], -1) > 0:
                self.ag.presented[f["id"]] = time.monotonic() + 300
            await self.prompt_field(owner)
        else:
            self.form = None
            try:
                ok = await self.ag.answer(f["id"], values, owner)
                if not ok:
                    raise RuntimeError("stale form")
                await self.receipt(sid, tr("Réponse prise en compte"))
            except Exception:
                await self.receipt(sid, tr("Non confirmé"))
                await self.say(
                    "error",
                    text=tr("Réponse non confirmée. Je ne la renvoie pas automatiquement."),
                )
            if owner.running and owner.cancel == self.cancel and self.form is None and self.forms:
                self.form = self.forms.pop(0)
                await self.prompt_field(self.form[-1])
        await self.final(sid)

    async def cancel_job(self, sid, t):
        # Invalidate queued instructions and pending voice decisions now.
        # The accepted turn is separate. Its tool results and questions must
        # stay visible even while the interrupt response is in flight.
        active = self.job if self.busy else None
        before = self.cancel
        self.cancel += 1
        self.done_pending = None
        self.awaiting.clear()
        if active and not active.aborted:
            if not active.dispatched and not active.received:
                # The delivery lock will check the flag before dispatch. A
                # missing receipt alone cannot establish that nothing ran.
                active.aborted = True
                active.abort_status = tr("Annulé avant envoi")
                active.success = False
                await self.receipt(active.id, active.abort_status)
            else:
                active.cancel = self.cancel
        dropped = 0
        while not self.pending.empty():
            discarded = self.pending.get_nowait()
            discarded.aborted, discarded.running = True, False
            self.finished.append(discarded)
            self.note_task(discarded)
            dropped += 1
            await self.receipt(discarded.id, tr("Annulé avant envoi"))
        if active and active.aborted:
            msg = tr("D’accord, j’arrête.")
        elif active:
            try:
                v = await a.wait_for(self.ag.stop(), 4)
                if v and v.get("interrupted"):
                    active.aborted = True
                    msg = tr("D’accord, j’arrête.")
                else:
                    msg = tr("Aucune interruption confirmée.")
            except Exception:
                msg = tr("Je n’ai pas pu confirmer l’arrêt.")
            if active.aborted:
                active.cancel = before
                active.success = False
                active.abort_status = msg
            elif active.running:
                active.voice = sid
        else:
            msg = tr("D’accord, j’arrête.") if dropped else tr("Aucune tâche en cours.")
        waiting = []
        if not active or active.aborted:
            waiting = ([self.form] if self.form else []) + self.forms[:]
            self.form = None
            self.forms.clear()
            self.recent_side.clear()
            self.reference_questions.clear()
            self.expired_field = None
        for old in waiting:
            with contextlib.suppress(Exception):
                await a.wait_for(
                    self.ag.rpc(
                        self.ag.sess + "/form/" + old[0]["id"] + "?message=Cancelled",
                        method="DELETE",
                    ),
                    2,
                )
        self.mem.add("event", msg)
        await self.immediate(sid, msg, t)
        await self.final(sid)
        return msg

    def remember(self, txt, answer, current=True):
        """Keep what the relay answered aloud in its memory, even when a newer sentence came meanwhile: it was shown and
        spoken. Only the latest exchange becomes a reference for OpenCode's next request."""
        if not answer:
            return
        self.last_full = answer
        pair = (
            ("Question : " if sl.lang() == "fr" else "Question: ")
            + clip(safe(txt), 300)
            + (" Réponse de la voix : " if sl.lang() == "fr" else " Voice reply: ")
            + clip(safe(answer), 520)
        )
        self.mem.add("oral", pair)
        self.note("You", answer)
        if not current:
            return
        self.asked_seq, self.asked_text = self.seq, answer
        self.reference_questions = (self.reference_questions + [clip(safe(txt), 380)])[-3:]
        self.recent_side = (self.recent_side + [pair])[-3:]

    def note_timing(self, sid, delay_ms, tts_ms, tag=None):
        """One line per answered turn in the Live home's timing.jsonl: end of speech to first sound as the page heard
        it, the synthesis, the turn's own measures, its last receipt, and whether OpenCode was working. No words."""
        home = os.environ.get("ALZEO_LIVE_HOME")
        if not home:
            return
        try:
            lang = sl.lang()
        except Exception:  # a measure never ends a session
            lang = None
        sid, delay_ms, tts_ms = int(sid), int(delay_ms), int(tts_ms)
        row = {"at": round(time.time(), 3), "id": sid, "delay_ms": delay_ms, "tts_ms": tts_ms, "tag": tag,
               "receipt": getattr(self, "labels", {}).get(sid), "busy": bool(getattr(self, "busy", False)),
               "lang": lang, **getattr(self, "turn_stats", {}).get(sid, {})}
        f = Path(home) / "timing.jsonl"
        with contextlib.suppress(Exception):
            if f.exists() and f.stat().st_size > 2_000_000:
                f.replace(f.with_suffix(".jsonl.1"))
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as out:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")

    def awaits_answer(self):
        """A question that a bare "oui" may answer: the relay's, in its answer to the turn before; or at the end of what
        OpenCode wrote, in this task, or in the one that ended with no turn since (its question still on screen). A
        question ends a sentence ("?" then a space or the end): a "?" inside a link asks nothing."""
        asked = lambda text: bool(re.search(r"\?\s*$", (text or "")[-300:]))
        return (
            (getattr(self, "asked_seq", -1) == self.seq and asked(getattr(self, "asked_text", "")))
            or asked(self.job.visible if self.job and self.job.running else "")
            or (getattr(self, "last_visible_seq", -1) == self.seq and asked(getattr(self, "last_visible", "")))
        )

    def share(self, references):
        """Live gives OpenCode the relay's latest exchanges with a request: noted, so that the relay can say what OpenCode
        saw (it once told the person that OpenCode had not seen its story, which OpenCode had received)."""
        if references:
            self.mem.add(
                "shared",
                ("Reçu avec cette demande, les échanges vocaux précédents : " if sl.lang() == "fr"
                 else "Received with this request, the earlier voice exchanges: ")
                + " | ".join(clip(safe(r), 300) for r in references),
            )

    def enriched(self, text, references=None):
        context = list(self.recent_side if references is None else references)
        if references is None:
            self.recent_side.clear()
            self.reference_questions.clear()
        if sl.lang() == "fr" and re.search(
            r"\b(?:combien (?:font|fait)|calcule|additionne) de (?:plus|moins|fois|multiplie|divise)\b",
            norm(text),
        ):
            text += " (Transcription ambiguë. Le son « de » pourrait désigner le nombre deux. Indique ton hypothèse avant de répondre.)"
        text = literal(text)
        if not context:
            return text
        if sl.lang() != "fr":
            return (
                "Recent voice exchanges: what the person asked and what the quick voice answered in your name, added by Live, not by the person. Reference only, no action to repeat. "
                + json.dumps(context, ensure_ascii=False)
                + "\nCurrent request: "
                + text
            )
        return (
            "Échanges vocaux récents : ce que la personne a demandé et ce que la voix rapide a répondu en ton nom, ajoutés par Live et non par la personne. Simples références, aucune action à rejouer : "
            + json.dumps(context, ensure_ascii=False)
            + "\nDemande actuelle : "
            + text
        )

    async def permission_reply(self, sid, txt, t):
        """A permission can also open while the router is running."""
        txt = address.bare(txt)
        if (assent(txt) or norm(txt) in sl.NO[sl.lang()]) and any(
            not c.done()
            for c, _ in getattr(getattr(self.ag, "approvals", None), "open", {}).values()
        ):
            # Keep the audible result attached to this turn while the user
            # decides on screen. This never answers the permission itself.
            if self.job and self.job.running and sid == self.seq:
                self.job.voice = sid
            # Permissions are decided on screen only. A spoken yes must not reach
            # the model as consent for this or any other action.
            await self.receipt(sid, tr("Rien lancé"))
            await self.immediate(
                sid,
                tr(
                    "Cette autorisation se valide à l’écran. Ta réponse orale n’a pas été transmise."
                ),
                t,
            )
            return True
        return False

    async def voice_control(self, kind, sid, t):
        # Silence drops what was queued to be said (it stays on screen); speech back on plays what was deferred.
        if kind == "MUET":
            self.playback.interrupt(False)
        await self.mode(kind == "VOIX", sid)
        # A recently closed form routes speech controls here, even if a worker is still composing the reply. Give its
        # final audio the same current turn as the normal in-task resume path.
        if kind == "VOIX" and self.want and sid == self.seq and self.job and self.job.running and self.job.cancel == self.cancel:
            self.job.voice = sid
        await self.receipt(sid, tr("Son actif") if self.want else tr("Silence"))
        if self.want:
            await self.immediate(sid, tr("Je t’écoute, le son est de retour."), t)
            self.deliver_deferred(sid, t)
        await self.final(sid)

    async def launch_job(self, sid, txt, t):
        if sid < getattr(self, "stop_seq", 0):
            await self.receipt(sid, tr("Annulé avant envoi"))  # asked before a stop: void
            return
        if await self.permission_reply(sid, txt, t):
            return
        if self.pending.full():
            await self.receipt(sid, tr("Rien lancé"))
            await self.say(
                "error",
                text=tr("Trop de demandes en attente. Cette phrase n’a pas été envoyée."),
            )
            return
        # Bind references now. Do not mix in a conversation that happens
        # while this instruction waits for its turn in the worker.
        prior = self.reference_questions[-1] if self.reference_questions else ""
        for ident, question in list(self.awaiting.items())[-2:]:
            if ident >= sid:
                continue
            # A follow-up can overtake a short voice answer. Carry the original
            # question as context, never execute a stale instruction by itself.
            prior = clip(safe(question), 380)
            self.recent_side.append(
                (
                    "Échange vocal en attente. Contexte uniquement. "
                    if sl.lang() == "fr"
                    else "Pending voice exchange. Context only. "
                )
                + prior
            )
            self.awaiting.pop(ident, None)
        self.read_all = False
        queued = Job(
            sid,
            txt,
            self.cancel,
            t,
            voice=sid,
            references=tuple(self.recent_side),
            previous=prior,
        )
        self.pending.put_nowait(queued)
        self.recent_side.clear()
        self.reference_questions.clear()
        await self.receipt(sid, tr("En attente") if self.busy else tr("Prise en charge…"))
        await self.say("busy", queued=self.busy)
        if self.playback.ready() and self.talking(sid):
            # A request to turn speech off takes precedence over missed audio.
            from cues import may_announce

            if await may_announce(self, queued) and self.deliver_deferred(sid, t):
                queued.announced = True

    async def respond_direct(self, kind, sid, txt, t, epoch, relay=False, said=("TALK", (), None)):
        try:
            if self.dead or epoch != self.cancel:
                return
            await self.receipt(sid, tr("Réponse…"))
            await self.say("busy", queued=False)
            if kind in ("STATUS", "AUDIO") and self.deliver_deferred(sid, t):
                await self.receipt(sid, tr("Répondu"))
                return
            try:
                answer = await front.reply(self, kind, txt, said=said)
            except Exception:
                answer = None
            if self.dead or epoch != self.cancel:
                return
            if answer:
                self.remember(txt, answer, sid == self.seq)
                await self.receipt(sid, tr("Répondu"))
                await self.immediate(sid, answer, t)
                self.deliver_deferred(sid, t)
            elif sid != self.seq:
                # Do not execute an older utterance after a newer correction. It was heard: say it went unanswered.
                await self.receipt(sid, tr("Rien lancé"))
                await self.say(
                    "note", text=tr("Pas de réponse sûre à ta phrase précédente : je passe à la suivante.")
                )
            elif kind == "REMEMBER":
                # A request to recall an earlier result must never rerun the tool.
                await self.receipt(sid, tr("Répondu"))
                await self.immediate(
                    sid, tr("Je ne trouve pas de réponse sûre dans notre session."), t
                )
            elif kind == "STATUS":
                # the state of the work, or a promise with nothing running: the code's own account, never a task
                await self.receipt(sid, tr("Répondu"))
                await self.immediate(sid, self.job.state() if self.job else tr("Je suis disponible, rien en cours."), t)
            elif relay:
                # Spoken to by name, the relay answers itself: it never hands the question over.
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(sid, tr("Je n’ai pas de réponse sûre à ça."), t)
            else:
                # Hand a new unanswered question to OpenCode once.
                await self.launch_job(sid, txt, t)
        finally:
            self.awaiting.pop(sid, None)
            self.sides.discard(a.current_task())
            await self.final(sid)

    async def submit(self, txt, stats):
        if not txt.strip() or self.dead:
            return
        t = time.monotonic()
        # "Hmm", or "ouais" while OpenCode works: nothing to answer and nothing to pass on. Read before the turn moves
        # on: a reply on its way, or speaking, stays this turn's and is heard (it was cut, and never spoken).
        working = bool(self.job and self.job.running and self.busy and self.job.cancel == self.cancel)
        asked, asked_by = self.asked_question()  # read before this turn moves the sequence on
        approving = any(
            not c.done() for c, _ in getattr(getattr(self.ag, "approvals", None), "open", {}).values()
        )
        if (
            self.form is None
            and not self.expired_field
            and not approving
            and not (getattr(self, "asked_seq", -1) == self.seq and not self.speaking and assent(txt))  # a yes to its offer
            and address.backchannel(
                address.bare(txt), working and not self.awaits_answer()
            )
        ):
            self.deliver_deferred(self.seq, t)
            await self.say("ignored")
            return
        released = stats.get("released") if isinstance(stats, dict) else None
        if released:
            # an unfinished sentence nothing followed: read again on its own turn, its words already on the page
            if released != self.seq:
                return
            sid = released
        else:
            replaces = None
            if self.held:
                before, at, held_sid = self.held
                self.held = None
                spoke = sum(stats.get(k) or 0 for k in ("speech", "silence")) / 1000 if isinstance(stats, dict) else 0
                if t - spoke - at < HOLD_MAX and not address.stop_words(txt) and action(address.bare(txt)) != "cancel":
                    txt = before.rstrip(" .…") + " " + txt.lstrip()
                    replaces = held_sid  # the page completes that bubble instead of adding one
            self.seq += 1
            sid = self.seq
            await self.cut(preserve=True)
            self.endpoints[sid] = t
            # what the turn measured, for the timing log the page completes once the answer sounds (no words kept)
            self.turn_stats = getattr(self, "turn_stats", {})
            self.turn_stats[sid] = {k: stats.get(k) for k in ("speech", "silence", "final", "extra", "segments", "retry_ms")
                                    if isinstance(stats, dict) and isinstance(stats.get(k), (int, float))}
            self.turn_stats.pop(sid - 64, None)
            self.endpoints.pop(sid - 64, None)
            self.done_pending = None
            self.progress.clear()
            await self.say(
                "user",
                id=sid,
                text=txt,
                stats=stats,
                listening=self.recognizing and self.listener.active,
                replaces=replaces,
            )
        plain = address.bare(txt)
        if action(plain) == "cancel":
            self.note("Person", txt, "a stop")
            self.playback.interrupt(False)
            await self.cancel_job(sid, t)
            return
        if await self.permission_reply(sid, txt, t):
            self.note("Person", txt, "an answer to the permission asked")
            await self.final(sid)
            return
        label = None
        current = self.form
        notes = self.relay_notes(asked, asked_by, released)
        stop = address.stop_words(txt)
        if self.h is not None and (router.decider.alpha or stop):
            async def thinking():
                await self.say("phase", id=sid, value="thinking")  # the page plays its tic-tac while the relay thinks

            seen = {"thinking": thinking}
            if stop:
                letter, p = "STOP", 1.0  # only stops: at once, never behind a slow read of a busy engine
            else:
                letter, p = await router.route(self.h, txt, self.log_lines(), self.state_card(), notes, seen)
            if self.dead or (released and released != self.seq):
                return
            label = "STOP" if letter is None and address.stop_words(txt) else router.decide(letter, p, working)
            if released and label == "UNFINISHED":
                label = "NOTHING"
            if getattr(self, "trace_row", None):  # the classifier's label, its confidence, and what Live does
                second = {k: seen[k] for k in ("first", "thought") if k in seen}  # only when read again
                self.trace_row(dir="front", id=sid, letter=letter, p=round(float(p), 3), hint=label, **second)
            # A request to change speech or to stop is not a form answer, unless it is one of the form's options.
            if label in ("MUTE", "UNMUTE", "STOP") and (current is not None or self.form is not None or self.expired_field):
                options = ()
                if self.form is not None:
                    field = self.form[0]["fields"][self.form[1]]
                    options = [norm(str(x.get("label", ""))) for x in field.get("options") or []]
                elif self.expired_field:
                    options = self.expired_field[1]
                if norm(txt) not in options:
                    self.note("Person", txt, HEARD_AS[label])
                    if label == "STOP":
                        await self.stop_all(sid, t)
                    else:
                        await self.voice_control("MUET" if label == "MUTE" else "VOIX", sid, t)
                    return
            if current is not self.form:
                # The question changed while classifying this utterance.
                self.note("Person", txt)
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(
                    sid, tr("Ma question a changé pendant que tu parlais. Réponds à la nouvelle."), t
                )
                await self.final(sid)
                return
        if self.expired_field:
            deadline, options = self.expired_field
            self.expired_field = None
            if (
                time.monotonic() < deadline
                and self.form is None
                and (
                    norm(txt) in options
                    or (not options and len(norm(txt).split()) <= 3 and "?" not in txt)
                )
            ):
                self.note("Person", txt)
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(
                    sid,
                    tr("Cette question est close. Répète si tu veux lancer une nouvelle demande."),
                    t,
                )
                await self.final(sid)
                return
        if self.form is not None:
            # a question of the agent's is open: the sentence answers it, unless the router read a question about the
            # work, the past or the assistant (the label, read above, says which; no second classifier)
            current = self.form
            field = current[0]["fields"][current[1]]
            exact = any(
                norm(str(x.get("label", ""))) == norm(txt) for x in field.get("options") or []
            )
            if label == "UNFINISHED" and not exact:
                await self.hold(sid, txt, t)  # the answer is not finished yet: it waits for the rest like any sentence
                return
            if label == "AGAIN" and not exact:  # not read: never sent as the agent's answer on a guess
                self.note("Person", txt, "not read: asked to say it again")
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(sid, tr("Je n’ai pas pu traiter cette phrase. Redis-la."), t)
                await self.final(sid)
                return
            if label == "NOTHING" and not exact:  # said to someone else, or a lone "euh": never the agent's answer
                self.note("Person", txt, HEARD_AS["NOTHING"])
                self.deliver_deferred(sid, t)
                if self.job and self.job.running:
                    self.job.voice = sid
                await self.receipt(sid, tr("Vu"))
                await self.final(sid)
                return
            if label == "READ" and not exact:
                self.note("Person", txt, HEARD_AS["READ"])
                if getattr(self, "cut_full", "") or (getattr(self, "cut_job", None) is self.job and getattr(self, "cut_rest", None)):
                    await self.read_all_of(sid, t)  # what was cut short comes first
                    return
                await self.receipt(sid, tr("Répondu"))
                await self.prompt_field(current[3])  # "repeat the question"
                await self.final(sid)
                return
            # a question to the relay is for it; anything else answers the agent, who waits (a "talk" without a
            # question mark, "choisis toi-même", is an answer too)
            asks = label in ("STATUS", "RECALL", "NOTIFY") or (label == "TALK" and "?" in txt)
            if exact or not asks:
                self.note("Person", txt, "an answer to the agent's question")
                await self.on_form(sid, txt, t)
                return
        # A sentence that opens with a name goes to it: "OpenCode, ..." to the agent as said, "Relais, ..." is answered
        # by the quick voice, which never starts work.
        to = address.addressee(txt) if self.form is None else None
        if to == "relay" and label in ("WORK", "ADD") and "opencode" in address.flat(txt).replace(" ", ""):
            to = "agent"  # "Relais, dis à OpenCode de…" asks to pass work on ("Relais, c'est quoi OpenCode ?" stays)
        if to == "agent" and label not in ("STOP", "MUTE", "UNMUTE", "WORK", "UNFINISHED"):
            label = "ADD" if working else "WORK"
        elif to == "relay" and label in ("WORK", "ADD"):
            self.note("Person", txt)
            await self.receipt(sid, tr("Rien lancé"))
            await self.immediate(sid, tr(NOT_SENT), t)
            await self.final(sid)
            return
        elif to == "relay" and label not in ("TALK", "STATUS", "RECALL", "STOP", "MUTE", "UNMUTE", "UNFINISHED", "READ", "NOTIFY"):
            label = "TALK"
        trace = getattr(self, "trace_row", None)
        if trace:
            trace(dir="route", id=sid, front=label, to=to, busy=working)
        if label == "AGAIN":  # the model could not read it: nothing on a guess, neither a task nor a correction
            self.note("Person", txt, "not read: asked to say it again")
            await self.receipt(sid, tr("Rien lancé"))
            await self.immediate(sid, tr("Je n’ai pas pu traiter cette phrase. Redis-la."), t)
            await self.final(sid)
            return
        heard = self.note("Person", txt, HEARD_AS.get(label, "")) if label != "UNFINISHED" else None
        if not self.form:
            if label == "NOTHING":
                self.deliver_deferred(sid, t)
                await self.receipt(sid, tr("Vu"))
                if self.job and self.job.running:
                    self.job.voice = sid
                await self.final(sid)
                return
            if label == "UNFINISHED":
                await self.hold(sid, txt, t)
                return
            if label == "STOP":
                await self.stop_all(sid, t)
                return
            if label in ("MUTE", "UNMUTE"):
                await self.voice_control("MUET" if label == "MUTE" else "VOIX", sid, t)
                return
            if label == "READ":
                await self.read_all_of(sid, t)
                return
        busy = bool(self.job and ((self.busy and self.job.cancel == self.cancel) or self.side_ids))
        if not busy and not self.form and label in ("TALK", "STATUS", "RECALL", "NOTIFY") and self.pending.empty():
            kind = {"TALK": "CHAT", "STATUS": "STATUS", "RECALL": "REMEMBER", "NOTIFY": "STATUS"}[label]
            self.awaiting[sid] = txt
            task = a.create_task(self.respond_direct(kind, sid, txt, t, self.cancel, relay=to == "relay",
                                                     said=(label, notes, heard)))
            self.sides.add(task)
            task.add_done_callback(self.sides.discard)
            return
        if busy:
            if len(self.sides) > 5:
                await self.receipt(sid, tr("Rien lancé"))
                await self.say(
                    "error",
                    text=tr(
                        "Plusieurs questions sont déjà en traitement. Je n’ai pas transmis cette phrase."
                    ),
                )
                return
            owner = self.job
            await self.receipt(sid, tr("Réponse…"))
            await self.say("busy", queued=False)
            kind = {"TALK": "QUESTION", "STATUS": "INFO", "RECALL": "MEM", "NOTIFY": "NOTIFY", "ADD": "STEER",
                    "WORK": "QUEUE"}.get(label, "STEER")
            task = a.create_task(self.secondary(owner, sid, txt, t, self.cancel, kind, to, said=(label, notes, heard)))
            self.sides.add(task)
            self.side_ids.add(sid)
            task.add_done_callback(self.sides.discard)
            task.add_done_callback(lambda finished: self.side_ids.discard(sid))
        else:
            await self.launch_job(sid, txt, t)

    def state_card(self):
        """What is true now, written by the code for the voice: it speaks of the work only from this (the code
        decides, the model words it). Plain English lines; the person's words and the agent's stay as they were. A
        fault here never costs the turn: the voice then answers from the other facts."""
        try:
            return self._state_card()
        except Exception as e:
            if getattr(self, "trace_row", None):
                self.trace_row(dir="log", level="ERROR", text="state card: " + type(e).__name__ + ": " + str(e)[:200])
            return ""

    def _state_card(self):
        now = time.localtime()
        days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        months = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                  "November", "December")
        lines = [f"Time: {now.tm_hour:02d}:{now.tm_min:02d}, {days[now.tm_wday]} {now.tm_mday} {months[now.tm_mon - 1]} {now.tm_year}."]
        job = self.job if self.job and self.job.running and self.job.cancel == self.cancel else None
        quote = lambda x, n=160: json.dumps(clip(safe(x), n), ensure_ascii=False)
        if job:
            since = int(time.monotonic() - (job.began or job.start))
            lines.append(f"Working: yes, for {since} seconds, on the request {quote(job.text)}.")
            lines.append("Right now: " + job.state())
            if job.steps:
                done = "; ".join(("" if ok else "failed: ") + sl.tool_label(label) for label, ok in job.steps[-8:])
                lines.append("Steps of this task so far: " + done + ".")
            if job.corrections:
                lines.append("Additions and corrections received for it: " + "; ".join(quote(c) for c in job.corrections) + ".")
            if job.visible:
                lines.append("What I last wrote for it: " + quote(job.visible, 300) + ".")
            lines.append("Remaining time: unknown.")
            if job.promised:
                lines.append("Promise: tell the person when this task is finished.")
        else:
            lines.append("Working: no, nothing is running now.")
        approvals = [d for c, d in getattr(getattr(self.ag, "approvals", None), "open", {}).values() if not c.done()]
        if approvals:  # its details are the request itself: shown on screen, never in what the voice may say
            lines.append("Waiting: the agent needs the person's approval on screen before it goes on.")
        queued = [q.text for q in list(getattr(self.pending, "_queue", ()))]
        if queued:
            lines.append("Waiting to start after it: " + "; ".join(quote(q) for q in queued) + ".")
        for old in list(self.finished)[-4:]:
            if old.aborted:
                lines.append(f"Stopped at the person's request: {quote(old.text)}.")
            elif old.success:
                lines.append(f"Finished: {quote(old.text)}, with the answer {quote(old.visible, 240)}.")
            else:
                lines.append(f"Ended without a confirmed result: {quote(old.text)}.")
        if self.files:
            lines.append("Files written or changed in this session: " + ", ".join(dict.fromkeys(self.files)) + ".")
        lines.append("Spoken replies: " + ("on." if self.want else "off, text only."))
        lines.append(front.device())
        return clip("\n".join(lines), CARD_MAX)

    def note(self, who, text, what=""):
        """One line of the session log: who said it, and what it was when that matters. The line is returned: the
        relay's answer to this very sentence leaves it out (the sentence is already the prompt's last line)."""
        if text and str(text).strip():
            body = json.dumps(clip(safe(plain_text(text)), 700), ensure_ascii=False)
            line = f"{who}{' (' + what + ')' if what else ''}: {body}"
            self.log.append(line)
            return line
        return None

    def note_task(self, job):
        """A task in the session log once it ended: what the agent did, by nature and target, and how it ended. The
        agent's reasoning and the files' contents stay out: the answer it gave is already in the log."""
        if job.steps:
            self.log.append("Agent steps for " + json.dumps(clip(safe(job.text), 120), ensure_ascii=False) + ": "
                            + "; ".join(("" if ok else "failed: ") + sl.tool_label(label) for label, ok in job.steps[-16:]) + ".")
        if job.aborted:
            self.log.append("Stopped at the person's request: " + json.dumps(clip(safe(job.text), 160), ensure_ascii=False) + ".")
        elif job.visible:
            self.note("You (the agent's final answer)", job.visible)
        else:
            self.log.append("Ended without a confirmed result: " + json.dumps(clip(safe(job.text), 160), ensure_ascii=False) + ".")

    def log_lines(self):
        """The session log for the relay, oldest first. It only grows: the same beginning, call after call, is what the
        engine's prefix cache reuses. Once very long, its oldest third gives way in one step, so that the new beginning
        then holds for many turns again."""
        size = sum(len(x) + 1 for x in self.log[self.log_start:])
        if size > LOG_MAX:
            while self.log_start < len(self.log) and size > LOG_MAX * 2 // 3:
                size -= len(self.log[self.log_start]) + 1
                self.log_start += 1
            del self.log[:self.log_start]  # what gave way is not kept: the log stays bounded
            self.log_start = 0
        return list(self.log)

    def relay_notes(self, asked, asked_by, released=None):
        """What the card cannot say about this very sentence: the question it may answer, and whether the person
        stopped after it (an unfinished sentence nothing followed)."""
        notes = []
        if self.form is not None and getattr(self, "form_text", ""):
            notes.append("The agent asks, on screen, and waits for the answer: «" + clip(safe(self.form_text), 240) + "»")
        elif asked:
            notes.append(("The agent just asked: «" if asked_by == "agent" else "You just asked: «") + clip(safe(asked), 200) + "»")
        if released:
            notes.append("The person stopped speaking after this sentence.")
        return notes

    async def relay_says(self, txt, label, notes, heard=None, metric=None):
        """The relay's answer: the letter it chose, on its prompt rebuilt with what is true now (the same beginning,
        so the engine only computes the new part). The log line of this very sentence (heard) stays out of it: the
        sentence is the prompt's last line already."""
        log = [line for line in self.log_lines() if line is not heard]
        full, real = router.prompt(sl.lang(), log, self.state_card(), txt, notes)
        return await router.answer(self.h, full, real, label, metric)

    def asked_question(self):
        """The question waiting for an answer, and who asked it: ("…?", "voice") for the quick voice's own question,
        ("…?", "agent") for the agent's; a question counts only when it ends what was said."""
        if not self.awaits_answer():
            return "", "agent"
        for text, who in ((getattr(self, "asked_text", "") if getattr(self, "asked_seq", -1) == self.seq else "", "voice"),
                          (self.job.visible if self.job and self.job.running else "", "agent"),
                          (getattr(self, "last_visible", "") if getattr(self, "last_visible_seq", -1) == self.seq else "", "agent")):
            found = re.findall(r"[^.!?…\n]*\?(?=\s*$)", (text or "")[-300:])
            if found:
                return found[-1].strip(), who
        return "", "agent"

    async def keep_promise(self, job):
        """"Tell me when it is ready": the answer that waited is said once the person is quiet (at most a minute)."""
        for _ in range(200):
            await a.sleep(0.3)
            if self.dead or getattr(self, "stop_seq", -1) > job.id:  # a stop since: nothing of it is said later
                return
            if not (self.listener.active or getattr(self, "recognizing", False) or self.speaking):
                break
        if not job.success:  # the promise holds for a task that failed too: it is said, not only shown
            await self.immediate(self.seq, tr("La tâche s’est arrêtée sans résultat sûr. Les détails sont à l’écran."),
                                 time.monotonic())
        elif self.playback.ready():
            self.deliver_deferred(self.seq, time.monotonic())

    async def read_all_of(self, sid, t):
        """"Read it all": the running answer is no longer cut after two sentences, or the last answer is read in full
        (the person chooses to hear everything)."""
        self.read_all = True
        running = self.job and self.job.running and self.job.cancel == self.cancel
        await self.receipt(sid, tr("Répondu"))
        cut = getattr(self, "cut_job", None)
        if running:
            self.job.voice = sid  # run_one says the rest of this answer on this turn, as it comes
        if running and (cut is self.job or self.job.spoke):
            # the answer being said: what the cut left unsaid now, the rest in full as it comes
            if cut is self.job and getattr(self, "cut_rest", None):
                rest, self.cut_rest = "".join(self.cut_rest), []
                await self.immediate(sid, rest, t)
        elif getattr(self, "cut_full", ""):
            await self.immediate(sid, self.cut_full, t)  # the latest answer that was cut
        elif running:
            self.job.promised = True  # kept when the task fails too (keep_promise)
            await self.immediate(sid, tr("D’accord, je te lirai tout dès que c’est prêt."), t)
        elif self.last_full:
            await self.immediate(sid, self.last_full, t)
        await self.final(sid)

    async def hold(self, sid, txt, t):
        """An unfinished sentence waits for the rest: nothing is sent; the next sentence within a few seconds joins it
        (hesitations and fragments never go to the agent alone). When nothing follows, the model reads it
        again knowing that the person stopped there: a request it first took for a fragment is not lost."""
        held = self.held = (txt, time.monotonic(), sid)
        await self.receipt(sid, tr("J’écoute la suite…"))
        if self.job and self.job.running:
            self.job.voice = sid
        await self.final(sid)
        task = a.create_task(self.release(sid, txt, held))
        self.sides.add(task)
        task.add_done_callback(self.sides.discard)

    async def release(self, sid, txt, held):
        waited = 0.0
        while True:
            await a.sleep(HOLD_S)
            waited += HOLD_S
            if self.held is not held or self.dead:
                return  # joined or replaced
            hearing = self.listener.active or getattr(self, "recognizing", False)
            if not hearing or waited >= HOLD_MAX:
                break  # quiet: read it again; still heard after the longest wait: read it all the same
        self.held = None
        inbound = getattr(self, "inbound", None)
        try:
            inbound.put_nowait((txt, {"released": sid}))  # in turn with any sentence the person says meanwhile
        except (AttributeError, a.QueueFull):
            await self.submit(txt, {"released": sid})

    async def stop_all(self, sid, t):
        """Everything stops at once, without a question: the voice, the running work, what waits after it. What is
        already done stays; asking again starts it again ("stop", "arrête", "laisse tomber")."""
        self.held = None
        self.stop_seq = sid  # every request for work made before this stop is void, even one still on its way
        await self.cut()  # what was about to be said goes too, not only what is playing
        if (self.job and self.job.running and self.busy) or not self.pending.empty():
            msg = await self.cancel_job(sid, t)
            self.playback.drop_waiting()  # what the stopped work had left to say, deferred meanwhile, is not said later
            await self.receipt(sid, tr("Arrêté") if msg == tr("D’accord, j’arrête.") else msg)
            return
        # nothing runs: a correction or a request still on its way is void too (launch_job reads stop_seq); an answer on
        # its way stays on screen, unsaid
        self.done_pending = None
        self.playback.drop_waiting()
        await self.receipt(sid, tr("Arrêté"))
        self.mem.add("event", tr("D’accord, j’arrête."))
        await self.immediate(sid, tr("D’accord, j’arrête."), t)
        await self.final(sid)

    async def secondary(self, job, sid, txt, t, cancel, kind="STEER", to=None, said=("TALK", (), None)):
        try:
            async with TurnOrder(self.order) as order:
                if self.dead or cancel != self.cancel:
                    return
                if job is None or job.cancel != self.cancel:
                    if to == "relay" or kind in ("QUESTION", "INFO", "MEM", "NOTIFY"):
                        # the work ended meanwhile: the relay still answers, and passes nothing on
                        answer = None
                        with contextlib.suppress(Exception):
                            answer = await front.reply(self, "CHAT", txt, said=("TALK", *said[1:]))
                        if self.dead or cancel != self.cancel:
                            return
                        await self.receipt(
                            sid, tr("Répondu") if answer else tr("Rien lancé")
                        )
                        self.remember(txt, answer, sid == self.seq)
                        await self.immediate(sid, answer or tr("Je n’ai pas de réponse sûre à ça."), t)
                        return
                    await self.launch_job(sid, txt, t)
                    return
                metric = {}
                snapshot = job.version
                self.searching.add(sid)
                history = []
                obs = {
                    "last_completed": self.recent_work,
                    "front": kind,
                    "travail": job.record(),
                    "mode": "oral" if self.want else "écrit",
                    "extraits": history,
                    "conversation": list(self.mem.oral),
                    "signal": self.last_audio,
                    "relay": to == "relay",
                    "agent": to == "agent",
                }

                async def reading():
                    nonlocal snapshot
                    order.release()
                    snapshot = job.version
                    obs["travail"] = job.record()

                obs["reading"] = reading
                obs["aside"] = lambda: (
                    self.cues.schedule(
                        self,
                        job,
                        "aside",
                        max(0.10, THINK_AFTER - (time.monotonic() - t)),
                        txt,
                    )
                    if sid == self.seq
                    else None
                )
                if to == "agent":
                    obs["aside"] = None  # nothing said before a sentence that goes to OpenCode as said
                obs["lookup"] = lambda: (
                    self.cues.schedule(self, job, "lookup", 0.24, txt) if sid == self.seq else None
                )
                answer = ""
                if kind in ("QUESTION", "INFO", "MEM", "NOTIFY"):
                    # a question, the state of the work, the past or a promise: the voice answers from the facts
                    if kind == "NOTIFY" and job.running:
                        job.promised = True
                    obs["say"] = lambda metric=None: self.relay_says(
                        txt, said[0] if said[0] in router.SAYS else "TALK", said[1], said[2], metric)
                    kind, answer = await side.compose(self.h, txt, obs, kind, metric)
                if getattr(self, "trace_row", None):  # what Live does with the label
                    self.trace_row(dir="side", id=sid, label=obs["front"], kind=kind, to=to)
                if self.dead or cancel != self.cancel:
                    return
                self.searching.discard(sid)
                if not order.held and kind not in ("DETAIL", "INCONNU", "QUESTION", "INFO", "NOTIFY"):
                    raise ValueError("read-only reply")
                if kind == "INCONNU":
                    # the voice had the whole session log: no search would find more
                    answer = tr("Je ne trouve pas de réponse sûre dans notre session.")
                if self.dead or cancel != self.cancel:
                    return
                if kind in ("INFO", "DETAIL", "INCONNU", "QUESTION", "NOTIFY"):
                    await self.receipt(sid, tr("Répondu"))
                if kind == "NOTIFY" and not answer:
                    answer = tr("D’accord, je te préviens dès que c’est fini.")
                template = False
                if kind == "INFO":
                    # A completed, unplayed result answers the question itself; without an answer from the voice, the
                    # code's own account of the work, refreshed if the work moves on before it is said
                    if self.done_pending and self.done_pending[:2] == (job, sid):
                        answer = ""
                    elif not answer:
                        answer, template = job.state(), True
                    if template and job.running:
                        self.progress[sid] = (job, answer)
                        job.signalled = (job.version, answer)
                if kind in ("STEER", "BOTH"):
                    if job.running and self.job is job:
                        await self.receipt(sid, tr("Prise en charge…"))
                    if self.dead or cancel != self.cancel:
                        return
                    if await self.permission_reply(sid, txt, t):
                        return
                    # Owner is captured at admission, never broadcast this to a later task.
                    saved = list(self.recent_side)
                    previous = list(self.reference_questions)
                    attempted = job.running and self.job is job
                    context = self.enriched(txt) if attempted else txt
                    confirmed = (
                        await self.ag.steer(context, job)
                        if job.running and self.job is job
                        else False
                    )
                    if self.dead or cancel != self.cancel:
                        return
                    if confirmed:
                        if kind != "BOTH" and sid == self.seq:
                            self.cues.schedule(self, job, "steer", 0.15, txt)
                        if sid == self.seq:
                            job.voice = sid
                        job.corrections.append(clip(safe(txt), 280))
                        self.mem.add("steer", txt)
                        if attempted:
                            self.share(saved)
                        job.version += 1
                        await self.receipt(sid, tr("Pris en charge"))
                        if kind == "BOTH" and self.want and job.running:
                            await self.immediate(
                                sid,
                                job.state() + tr(" Ta consigne a été transmise."),
                                t,
                            )
                    else:
                        # The session finished between observing it and the
                        # delivery lock. No request was sent. Restore references.
                        if attempted:
                            self.recent_side = (saved + self.recent_side)[-3:]
                            self.reference_questions = (previous + self.reference_questions)[-3:]
                        await self.launch_job(sid, txt, t)
                elif kind == "QUEUE":
                    await self.launch_job(sid, txt, t)
                elif answer:
                    if kind == "DETAIL" and snapshot != job.version and job.last:
                        answer = answer + tr(" Dernier état : ") + job.state()
                    # Neither a stop confirmation nor an ambiguous fragment
                    # should enter the worker context on the next turn.
                    self.remember(txt, answer, sid == self.seq)
                    if kind == "INFO" and template and sid in self.progress:
                        await self.say("part", id=sid, text=answer, role="voice")
                        self.queue_speech(sid, answer, t, "progress")
                    else:
                        await self.immediate(sid, answer, t)
                if kind != "QUEUE" and sid == self.seq and job.running:
                    job.voice = sid
                if self.ag.test:
                    print("voice", sid, kind, ms(t), metric, flush=True)
        except Exception as e:
            if self.ag.test:
                print("side-error", type(e).__name__, flush=True)
            if not self.dead and cancel == self.cancel:
                if locals().get("attempted"):
                    await self.receipt(sid, tr("Non confirmé"))
                    await self.immediate(
                        sid,
                        tr("Je n’ai pas la confirmation que ta demande est passée. Je ne la renvoie pas d’office."),
                        t,
                    )
                else:
                    await self.receipt(sid, tr("Rien lancé"))
                    await self.immediate(sid, tr("Je n’ai pas pu traiter cette phrase. Redis-la."), t)
        finally:
            self.searching.discard(sid)
            if self.done_pending and self.talking(sid) and self.done_pending[:2] == (job, sid):
                _, _, passage = self.done_pending
                self.done_pending = None
                result = passage.text
                valid = cancel == self.cancel == job.cancel
                routed = locals().get("kind")
                if valid and routed == "QUEUE":
                    self.playback.defer(passage)
                elif valid and result != locals().get("answer"):
                    if not passage.started:
                        for segment in self.capped(result):
                            self.queue_speech(sid, Segment(segment, passage), t)
                else:
                    self.playback.discard(passage)
            if (
                cancel == self.cancel
                and job.cancel == cancel
                and locals().get("kind")
                in ("INFO", "QUESTION", "DETAIL", "INCONNU", "BOTH", "STEER", "NOTIFY")
            ):
                self.deliver_deferred(sid, t)
            self.side_ids.discard(sid)
            self.sides.discard(a.current_task())
            await self.final(sid)

    async def end_controls(self):
        self.cues.forget()
        for f, *_ in self.forms:
            with contextlib.suppress(Exception):
                await self.ag.rpc(
                    self.ag.sess + "/form/" + f["id"] + "?message=Voice%20session%20closed",
                    method="DELETE",
                )
        self.forms.clear()
        for task in list(self.sides):
            task.cancel()
        await a.gather(*list(self.sides), return_exceptions=True)
        if self.form is not None:
            f = self.form[0]
            self.form = None
            with contextlib.suppress(Exception):
                await self.ag.rpc(
                    self.ag.sess + "/form/" + f["id"] + "?message=Voice%20session%20closed",
                    method="DELETE",
                )

    async def run_agent(self):
        while not self.dead:
            job = await self.pending.get()
            if self.dead:
                return
            if job.cancel != self.cancel:
                continue
            job.began = time.monotonic()
            await self.run_one(job)

    async def run_one(self, job):
        # Each callback closes over one owner, including late approvals.
        if job.voice < self.seq and not self.sides and self.pending.empty():
            job.voice = self.seq
        self.busy = True
        self.job = job
        if job.voice == job.id:
            self.cues.prime(self, job)
        await self.say("worker", running=True, id=job.id)
        self.mem.add("task", job.text)
        self.share(job.references)
        job.status = tr("J’ai commencé, pas encore de résultat.")
        buf = ""
        out = 0
        turnmode = False
        audible = 0
        passage = None
        queued = ""

        async def emit(k, val):
            nonlocal buf, out, turnmode, audible, passage, queued
            if self.dead or job.cancel != self.cancel:
                # A question nobody will hear must not keep OpenCode waiting.
                if k == "form":
                    reason = "Voice%20session%20closed" if self.dead else "Cancelled"
                    with contextlib.suppress(Exception):
                        await self.ag.rpc(
                            self.ag.sess + "/form/" + val["id"] + "?message=" + reason,
                            method="DELETE",
                        )
                return
            if k == "dispatch":
                job.dispatched = True
            elif k == "receipt":
                job.received = True
                await self.receipt(job.id, tr("Pris en charge"))
                self.cues.schedule(
                    self,
                    job,
                    "thinking",
                    max(0.04, THINK_AFTER - (time.monotonic() - job.start)),
                )
            elif k == "mode":
                turnmode = True
                buf = ""
                return await self.mode(val == "voix", job.id)
            elif k == "lookup":
                return await self.mem.context(val, True)
            elif k == "thinking":
                job.phase = "reasoning"
                job.transitions += 1
                await self.say("phase", id=job.id, value="thinking")
                if not job.last:
                    self.cues.transition(self, job, "thinking", 4.2)
            elif k == "step":
                job.phase = "next"
                job.transitions += 1
                job.status = tr("Je prépare la suite.")
                if job.voice == self.seq:
                    job.spoke = False
            elif k == "compaction":
                job.compacting = val == "started"
                job.version += 1
                msg = {
                    "started": tr("Résumé du contexte en cours"),
                    "ended": tr("Contexte résumé"),
                    "failed": tr("Résumé interrompu"),
                }[val]
                if job.compacting:
                    self.cues.schedule(self, job, "compaction", 1.3)
                self.mem.add("event", msg)
                if val == "ended":
                    self.mem.compactions += 1
                await self.say("note", text=msg)
            elif k == "approval":
                await self.say(
                    "note",
                    text=tr(
                        "Cette question demandait un formulaire, je la repose autrement."
                    ),
                )
            elif k == "form_closed":
                self.forms[:] = [x for x in self.forms if x[0]["id"] != val]
                if self.form and self.form[0]["id"] == val:
                    field, index, _, _ = self.form
                    self.expired_field = (
                        time.monotonic() + 15,
                        {norm(x["label"]) for x in field["fields"][index].get("options") or []},
                    )
                    self.form = self.forms.pop(0) if self.forms else None
                    if self.form:
                        await self.prompt_field(self.form[-1])
                await self.say("note", text=tr("La question sans réponse a été fermée."))
            elif k == "form":
                if self.form or self.forms:
                    self.forms.append((val, 0, {}, job))
                else:
                    self.form = (val, 0, {}, job)
                    await self.prompt_field(job)
            elif k == "tool":
                val, ref = val if isinstance(val, tuple) else (val, None)
                job.tool = val
                job.phase = "preparing"
                job.transitions += 1
                await self.say("tool", id=job.id, name=val, ref=ref)
                if val in ("write", "edit"):
                    self.cues.transition(self, job, val, 0.85)
            elif k == "started":
                name, ident, inputs = val
                if not job.calls.start(name, ident, inputs):
                    return
                label = tool_label(name, inputs)
                job.current[ident] = label
                job.version += 1
                job.phase = "running"
                job.transitions += 1
                self.cues.schedule(
                    self,
                    job,
                    name,
                    max(0.12, 1.58 - (time.monotonic() - job.start)),
                    tool_id=ident,
                )
                display = sl.tool_label(label)
                await self.say("file", id=job.id, label=display[0].upper() + display[1:], ref=ident)
            elif k == "result":
                name, ident, ok, parts = val
                if not job.calls.finish(name, ident, ok):
                    return
                label = job.current.pop(ident, TOOLS.get(name, "outil"))
                job.steps.append((label, ok))
                if ok and name in ("write", "edit") and " · " in label:
                    self.files.append(label.split(" · ", 1)[1])
                job.phase = "result"
                job.transitions += 1
                code = ""
                if (
                    not ok
                    and name in ("webfetch", "websearch_web_search")
                    and parts
                    and isinstance(parts[0], dict)
                    and parts[0].get("type") == "http_status"
                ):
                    value = parts[0].get("value", "")
                    if isinstance(value, str) and re.fullmatch("HTTP [45][0-9]{2}", value):
                        code = value
                job.last = (
                    tr("Retour reçu pour ") if ok else tr("Erreur signalée par ")
                ) + sl.tool_label(label)
                if code:
                    job.last += " (" + code + ")"
                if not ok and not code:
                    job.last += tr(" (cause non confirmée)")
                job.last += "."
                if ok:
                    subject = label.partition(" · ")[2] or tr("le fichier")
                    line = {
                        "edit": tr("J’ai modifié ") + subject + ".",
                        "write": tr("J’ai écrit ") + subject + ".",
                        "read": tr("J’ai lu ") + subject + ".",
                        "webfetch": tr("J’ai reçu la page."),
                        "parole_retrouver": tr("J’ai retrouvé notre échange."),
                    }.get(name)
                    job.milestone = line or ""
                    self.cues.update(self, job, name)
                else:
                    job.milestone = (
                        tr("La page a renvoyé ") + code + "."
                        if code
                        else tr("Un outil a signalé une erreur.")
                    )
                job.version += 1
                self.mem.add(
                    "tool",
                    job.last
                    if not ok or name == "parole_retrouver"
                    else job.last + " " + brief_content(parts),
                )
                await self.say("result", id=job.id, ref=ident, ok=ok, tool=label, code=code)
            elif k == "part":
                if getattr(self, "read_all", False) and audible != job.voice and self.talking(job.voice) and job.spoke:
                    audible = job.voice  # "read it all" was asked while this answer was being said
                if not out or not job.spoke:
                    audible = job.voice
                    job.spoke = True
                    queued = ""
                    passage = self.playback.begin(job.id) if self.want else None
                if job.phase != "visible":
                    job.phase = "visible"
                    job.transitions += 1
                out += 1
                await self.say("part", id=job.id, text=val, role="work")
                if self.talking(audible):
                    buf += val
                    for seg in self.split(buf):
                        buf = buf[len(seg) :]
                        queued += seg
                        self.say_part(audible, seg, passage, job)
            elif k in ("visible", "replace"):
                if k == "replace":
                    if not val.strip():
                        job.spoke = False
                    # A final text can correct just the unspoken tail. Keep
                    # the prefix already queued. If that changed too, retire
                    # only this passage and split the replacement as usual.
                    if self.talking(audible) and passage is not None:
                        if not val.startswith(queued) or not val.strip():
                            self.playback.discard(passage)
                            if queued:
                                await self.say("withdraw", piece=passage.token)
                            queued = ""
                            passage = self.playback.begin(job.id) if val.strip() else None
                        buf = val[len(queued) :]
                    else:
                        buf = ""
                    await self.say("correction", id=job.id, text=val)
                else:
                    job.visible = val[-1]
                    job.version += 1
                    self.mem.add("visible", job.visible)
                    if job.visible.strip():
                        self.last_full = job.visible  # the latest answer, for "read it all"
                        # the latest agent answer decides: cut, it is the one to read; said in full, an older cut
                        # one is not read over it
                        self.cut_full = job.visible if getattr(self, "cut_job", None) is job else ""
                    if getattr(self, "read_all", False) and audible != job.voice and self.talking(job.voice) and job.spoke:
                        audible = job.voice
                    if passage is not None:
                        passage.text = job.visible
                    if self.talking(audible):
                        for seg in self.split(buf, True):
                            self.say_part(audible, seg, passage, job)
                    elif passage is not None and passage.started:
                        pass
                    elif job.visible and self.seq in self.side_ids and self.seq > job.id:
                        if self.want and self.playback.retain(passage):
                            self.done_pending = (job, self.seq, passage)
                    elif job.visible and self.talking(job.voice) and audible != job.voice:
                        if not self.playback.retain(passage):
                            passage = self.playback.begin(job.id)
                            passage.text = job.visible
                        for segment in self.capped(job.visible):
                            self.queue_speech(job.voice, Segment(segment, passage), job.start)
                    elif job.visible and self.want and job.cancel == self.cancel:
                        # The user began speaking before the router knew
                        # whether this was a status question or a new task.
                        self.playback.defer(passage)
                    if passage and not job.visible.strip():
                        self.playback.discard(passage)
                    buf = ""
                    job.spoke = False
                await self.say("boundary", id=job.id, role="work")

        try:
            await self.ag.ask(self.enriched(job.text, job.references), emit, job)
            job.success = job.cancel == self.cancel and not job.aborted and bool(job.visible.strip())
            if not out and not turnmode and job.cancel == self.cancel:
                await self.say(
                    "error",
                    text=tr("Je n’ai pas obtenu de réponse, je ne relance rien d’office."),
                )
        except Exception as e:
            if self.ag.test:
                print("agent-error", type(e).__name__, flush=True)
            if job.cancel == self.cancel:
                if not job.received:
                    await self.receipt(job.id, tr("Non confirmé"))
                await self.say(
                    "error",
                    text=tr("Je n’ai pas la confirmation du résultat. Vérifie avant de recommencer."),
                )
        finally:
            if passage and not passage.text.strip():
                self.playback.discard(passage)
            job.phase = "done"
            job.transitions += 1
            job.compacting = False
            job.running = self.busy = False
            self.finished.append(job)  # done or stopped, for the router and the voice's account of the work
            if job.promised and not job.aborted:
                task = a.create_task(self.keep_promise(job))
                self.sides.add(task)
                task.add_done_callback(self.sides.discard)
            await self.say("worker", running=False, id=job.id)
            if self.form and self.form[-1] is job:
                field, index, _, _ = self.form
                choices = field["fields"][index].get("options", [])
                self.expired_field = (
                    time.monotonic() + 15,
                    {norm(x["label"]) for x in choices or []},
                )
                self.form = None
            # a stopped task's last question is void: a later "oui" must not answer it
            self.last_visible, self.last_visible_seq = ("", -1) if job.aborted else (job.visible or "", self.seq)
            if job.visible:
                self.last_full = job.visible
            self.note_task(job)
            if job.success and job.visible and job.calls.serial:
                self.recent_work = {
                    "instruction": clip(safe(job.text), 224),
                    "result": clip(safe(job.visible), 480),
                    "caller": "OpenCode",
                }
            self.forms.clear()
            await self.final(job.id, agent=ms(job.start))
