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
import side, front
import address
from cues import Cues, THINK_AFTER


# Work said to the relay: the relay never acts nor passes it on.
NOT_SENT = "Avec « relais », je réponds sans rien lancer. Redis-le sans « relais » pour que je le fasse."


def assent(txt):
    """Recognize a bare response to a pending prompt, never a new command.

    Only an exact YES can confirm a stop. A softer answer asks again. Avoid
    prefix checks: 'yes, use blue' still has to reach the running agent.
    """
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
    generating: int = 0

    def activity(self, seconds):
        self.generating = next((k for k in (180, 120, 75, 45, 24, 10) if seconds >= k), 0)

    def live_progress(self):
        if (
            self.phase not in ("reasoning", "preparing")
            or not self.generating
            or sl.lang() not in ("fr", "en")
        ):
            return ""
        if self.phase == "preparing" and self.tool in ("edit", "write"):
            if sl.lang() == "fr":
                return "OpenCode prépare le fichier. L’enregistrement n’est pas encore confirmé."
            return "OpenCode is still drafting the file. Saving has not been confirmed."
        if self.generating >= 45:
            if sl.lang() == "fr":
                return f"Nano continue à générer. Cette étape dépasse {self.generating} secondes."
            return f"Nano is still generating. This step has taken over {self.generating} seconds."
        if self.generating >= 24:
            if sl.lang() == "fr":
                return "Nano travaille toujours sur cette étape. Pas encore de réponse à lire."
            return "Nano is working on this step. There is no answer to read yet."
        if sl.lang() == "fr":
            return "OpenCode attend la réponse de Nano. La génération est en cours."
        return "OpenCode is waiting for Nano. Generation is in progress."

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
        progress = self.live_progress()
        if progress:
            return progress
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
        if self.phase == "reasoning" and self.last and sl.lang() in ("fr", "en"):
            if sl.lang() == "fr":
                return "OpenCode réfléchit à la suite. Aucun nouvel outil n’est en cours."
            return "OpenCode is working out the next step. No tool is currently running."
        if self.milestone:
            return self.milestone + tr(" Je continue.")
        if self.phase == "reasoning" and not self.last:
            return tr("Je réfléchis encore, je n’ai rien lancé pour l’instant.")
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
        self.confirm = None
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

    def queue_speech(self, sid, txt, t, tag="answer"):
        if self.talking(sid) and txt.strip():
            if getattr(self, "trace_row", None):
                self.trace_row(dir="queue", id=sid, tag=tag, text=str(txt)[:240])
            self.play.put_nowait((self.epoch, sid, txt, t, tag))

    def deliver_deferred(self, sid, t):
        if not self.talking(sid) or not self.playback.ready():
            return False
        for item in self.playback.resume():
            # Never enqueue a second instruction or duplicate the displayed text.
            chunks = list(self.split(item.text, True))
            if chunks and sl.lang() in ("fr", "en"):
                lead = "Voici ma réponse. " if sl.lang() == "fr" else "Here’s my answer. "
                chunks[0] = lead + chunks[0]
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
        if on:
            self.playback.unpause(source)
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
        self.confirm = None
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
        while not self.pending.empty():
            discarded = self.pending.get_nowait()
            await self.receipt(discarded.id, tr("Annulé avant envoi"))
        if active and active.aborted:
            msg = active.abort_status or tr("Aucune interruption confirmée.")
        elif active:
            try:
                v = await a.wait_for(self.ag.stop(), 4)
                if v and v.get("interrupted"):
                    active.aborted = True
                    msg = tr("Interruption confirmée. Les actions déjà faites restent en place.")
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
            msg = tr("Aucune tâche en cours.")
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
        pair = (
            ("Question : " if sl.lang() == "fr" else "Question: ")
            + clip(safe(txt), 300)
            + (" Réponse de la voix : " if sl.lang() == "fr" else " Voice reply: ")
            + clip(safe(answer), 520)
        )
        self.mem.add("oral", pair)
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
        asked = lambda text: bool(re.search(r"\?(?=\s|$)", (text or "")[-300:]))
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
        # A pause can finish before the worker. If its result arrived
        # while we were quiet, turning speech back on must keep it.
        if kind == "MUET":
            self.playback.interrupt(False)
        if kind != "PAUSE":
            await self.mode(kind == "VOIX", sid)
            # A recently closed form routes speech controls here, even if a
            # worker is still composing the reply. Give its final audio the
            # same current turn as the normal in-task resume path.
            if (
                kind == "VOIX"
                and self.want
                and sid == self.seq
                and self.job
                and self.job.running
                and self.job.cancel == self.cancel
            ):
                self.job.voice = sid
            await self.receipt(sid, tr("Son actif") if self.want else tr("Silence"))
            if self.want:
                await self.immediate(sid, tr("Je t’écoute, le son est de retour."), t)
                self.deliver_deferred(sid, t)
        else:
            # A question may have arrived between the mic cut and the decision.
            if sid == self.seq:
                await self.cut(preserve=True)
                if sid == self.seq:
                    self.playback.pause(sid)
            await self.receipt(sid, tr("Répondu, rien lancé"))
        await self.final(sid)

    async def launch_job(self, sid, txt, t):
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

    async def respond_direct(self, kind, sid, txt, t, epoch, relay=False):
        try:
            if self.dead or epoch != self.cancel:
                return
            await self.receipt(sid, tr("Réponse…"))
            await self.say("busy", queued=False)
            if kind in ("STATUS", "AUDIO") and self.deliver_deferred(sid, t):
                await self.receipt(sid, tr("Répondu"))
                return
            try:
                answer = await front.reply(self, kind, txt)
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
                await self.receipt(sid, tr("Répondu, rien lancé"))
                await self.immediate(
                    sid, tr("Je ne trouve pas de réponse sûre dans notre session."), t
                )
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
        # on: a reply on its way, or speaking, stays this turn's and is heard (it was cut, and never spoken). A pending
        # stop question stays open, its deadline unchanged.
        working = bool(self.job and self.job.running and self.busy and self.job.cancel == self.cancel)
        approving = any(
            not c.done() for c, _ in getattr(getattr(self.ag, "approvals", None), "open", {}).values()
        )
        if (
            self.form is None
            and not self.expired_field
            and not approving
            and address.backchannel(
                address.bare(txt), working and not self.confirm and not self.awaits_answer()
            )
        ):
            self.deliver_deferred(self.seq, t)
            await self.say("ignored")
            return
        self.seq += 1
        sid = self.seq
        self.playback.new_turn(sid)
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
        )
        plain = address.bare(txt)
        if action(plain) == "cancel":
            self.playback.interrupt(False)
            await self.cancel_job(sid, t)
            return
        # A spoken confirmation can answer our own stop prompt. It is
        # never forwarded as an OpenCode permission decision.
        if self.confirm:
            job, deadline = self.confirm
            self.confirm = None
            valid = job is self.job and job.running and time.monotonic() < deadline
            if not valid and (assent(plain) or norm(plain) in sl.NO[sl.lang()]):
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(
                    sid,
                    tr("Cette confirmation a expiré. Aucune nouvelle demande transmise."),
                    t,
                )
                await self.final(sid)
                return
            if valid:
                if norm(plain) in sl.YES[sl.lang()]:
                    await self.cancel_job(sid, t)
                    return
                if norm(plain) in sl.NO[sl.lang()]:
                    await self.say("note", text=tr("Le travail continue"))
                    job.voice = sid
                    await self.final(sid)
                    return
                if assent(plain):
                    # Keep the original deadline. A hesitant reply must not
                    # extend the question or create a new worker request.
                    self.confirm = (job, deadline)
                    await self.receipt(sid, tr("À confirmer"))
                    await self.immediate(
                        sid, tr("Dois-je interrompre le travail ? Dis oui ou non."), t
                    )
                    await self.final(sid)
                    return
        if await self.permission_reply(sid, txt, t):
            await self.final(sid)
            return
        front_hint = None
        current = self.form
        if self.h is not None and front.decider.alpha:
            k, p = await front.choose(self.h, txt)
            if self.dead:
                return
            front_hint = front.destination(k, p)
            if getattr(self, "trace_row", None):  # the classifier's letter, its confidence, and where it leads
                self.trace_row(dir="front", id=sid, letter=k, p=round(float(p), 3) if p is not None else None, hint=front_hint)
            # A request to change speech is not a form answer. A purely
            # conversational reply in flight does not turn it into work.
            if front_hint in ("MUET", "VOIX", "PAUSE") and (
                current is not None
                or self.form is not None
                or self.expired_field
                or not (
                    self.job and self.job.cancel == self.cancel and (self.busy or self.side_ids)
                )
            ):
                options = ()
                if self.form is not None:
                    field = self.form[0]["fields"][self.form[1]]
                    options = [norm(str(x.get("label", ""))) for x in field.get("options") or []]
                elif self.expired_field:
                    options = self.expired_field[1]
                if norm(txt) not in options:
                    await self.voice_control(front_hint, sid, t)
                    return
            if current is not self.form:
                # The question changed while classifying this utterance.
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
                await self.receipt(sid, tr("Rien lancé"))
                await self.immediate(
                    sid,
                    tr("Cette question est close. Répète si tu veux lancer une nouvelle demande."),
                    t,
                )
                await self.final(sid)
                return
        if self.form is not None:
            current = self.form
            try:
                hint = await a.wait_for(side.hint(txt), 3.0)
            except Exception:
                hint = "unknown"
            if current is not self.form or hint == "unknown":
                await self.immediate(
                    sid,
                    tr("Je n’ai pas compris si c’est ta réponse à ma question. Redis-la, ou réponds à l’écran."),
                    t,
                )
                await self.final(sid)
                return
            field = current[0]["fields"][current[1]]
            exact = any(
                norm(str(x.get("label", ""))) == norm(txt) for x in field.get("options") or []
            )
            if exact or (
                hint != "progress"
                and not (hint in ("identity", "history") and txt.rstrip().endswith("?"))
            ):
                await self.on_form(sid, txt, t)
                return
        # A sentence that names its voice goes to it: "OpenCode, ..." to OpenCode, "Relais, ..." or "sans le transmettre"
        # to the relay, which then answers itself and passes nothing on.
        to = address.addressee(txt) if self.form is None else None
        if to == "agent":
            front_hint = None
        elif to == "relay" and front_hint == "WORK" and not working:
            # work said to the relay: it never acts nor passes it on, and says how to give it to OpenCode
            await self.receipt(sid, tr("Rien lancé"))
            await self.immediate(sid, tr(NOT_SENT), t)
            await self.final(sid)
            return
        elif to == "relay" and front_hint not in ("CHAT", "REMEMBER", "STATUS", "DEVICE", "AUDIO"):
            front_hint = "CHAT"
        trace = getattr(self, "trace_row", None)
        if trace:
            trace(dir="route", id=sid, front=front_hint, to=to, busy=working)
        if front_hint and not self.form:
            kind = front_hint
            if kind == "ASIDE":
                self.deliver_deferred(sid, t)
                await self.receipt(sid, tr("Vu"))
                if self.job and self.job.running:
                    self.job.voice = sid
                await self.final(sid)
                return
            if (
                kind == "AUDIO"
                or (
                    not self.busy
                    and self.pending.empty()
                    and kind in ("STATUS", "CHAT", "REMEMBER", "DEVICE")
                )
                or (to == "relay" and not working)
            ):
                if self.busy and self.job:
                    self.job.voice = sid
                self.awaiting[sid] = txt
                task = a.create_task(
                    self.respond_direct(kind, sid, txt, t, self.cancel, relay=to == "relay")
                )
                self.sides.add(task)
                task.add_done_callback(self.sides.discard)
                return
        if self.job and ((self.busy and self.job.cancel == self.cancel) or self.side_ids):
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
            task = a.create_task(self.secondary(owner, sid, txt, t, self.cancel, front_hint, to))
            self.sides.add(task)
            self.side_ids.add(sid)
            task.add_done_callback(self.sides.discard)
            task.add_done_callback(lambda finished: self.side_ids.discard(sid))
        else:
            await self.launch_job(sid, txt, t)

    async def secondary(self, job, sid, txt, t, cancel, front_hint=None, to=None):
        try:
            async with TurnOrder(self.order) as order:
                if self.dead or cancel != self.cancel:
                    return
                if job is None or job.cancel != self.cancel:
                    if to == "relay":
                        # the work ended meanwhile: the relay still answers, and passes nothing on
                        answer = None
                        with contextlib.suppress(Exception):
                            answer = await front.reply(self, "CHAT", txt)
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
                    "front": front_hint,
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
                    history[:] = await self.mem.context(txt, False)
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
                # named, OpenCode gets it as said (side.route keeps a stop, a pause or a change of voice); said to the
                # relay, it is answered and never passed on
                try:
                    kind, answer = await side.route(self.h, txt, obs, metric)
                except Exception:
                    if to != "agent":
                        raise
                    kind, answer = "STEER", ""  # the router failed: a sentence named for OpenCode still reaches it
                label = kind
                if to == "relay" and kind in ("STEER", "BOTH", "QUEUE", "CLARIFY"):
                    kind, answer = "QUESTION", tr(NOT_SENT)
                if to == "agent" and kind not in ("ARRET", "PAUSE", "MUET", "VOIX", "MUET+STEER", "VOIX+STEER", "QUEUE"):
                    kind, answer = "STEER", ""
                if getattr(self, "trace_row", None):  # what the router read, and what Live does with it
                    self.trace_row(dir="side", id=sid, label=label, kind=kind, to=to)
                if self.dead or cancel != self.cancel:
                    return
                self.searching.discard(sid)
                if not order.held and kind not in ("DETAIL", "INCONNU", "QUESTION"):
                    raise ValueError("read-only reply")
                if kind == "INCONNU":
                    deep = await self.mem.context(txt, True)
                    if deep != history:
                        obs.update(extraits=deep, travail=job.record())
                        k, v = await side.recall(self.h, txt, obs, metric)
                        if k == "DETAIL" and v:
                            kind, answer = k, v
                    if kind == "INCONNU":
                        answer = tr("Je ne trouve pas de réponse sûre dans notre session.")
                if self.dead or cancel != self.cancel:
                    return
                if kind.startswith(("MUET", "VOIX")):
                    await self.mode(kind.startswith("VOIX"), sid)
                    await self.receipt(
                        sid,
                        tr("Son actif") if self.want else tr("Silence"),
                    )
                    if "+" in kind:
                        kind = "STEER"
                    elif kind == "VOIX" and self.want:
                        answer = tr("Je t’écoute, le son est de retour.")
                if kind in ("ARRET", "MUET"):
                    self.playback.interrupt(False)
                if kind == "CLARIFY":
                    await self.receipt(sid, tr("Rien lancé"))
                elif kind in ("INFO", "DETAIL", "INCONNU", "QUESTION", "ARRET", "PAUSE"):
                    await self.receipt(
                        sid,
                        tr("Répondu, rien lancé") if kind != "ARRET" else tr("À confirmer"),
                    )
                if kind == "INFO":
                    # A completed, unplayed result can answer the question.
                    # If the speaker interrupted an earlier stream, its old
                    # audio is gone. Give a fresh status instead of silence.
                    delivered = self.done_pending and self.done_pending[:2] == (
                        job,
                        sid,
                    )
                    if delivered:
                        answer = ""
                    elif job.spoke and job.phase == "visible" and not job.current:
                        answer = " ".join(
                            filter(None, (job.milestone, tr("Je rédige ma réponse.")))
                        )
                    else:
                        answer = job.state()
                        if job.running:
                            self.progress[sid] = (job, answer)
                            job.signalled = (job.version, answer)
                if kind == "ARRET":
                    if job.running and self.job is job and sid == self.seq:
                        self.confirm = (job, time.monotonic() + 14)
                        answer = tr("Dois-je interrompre le travail ? Dis oui ou non.")
                    else:
                        answer = tr("Cette tâche n’est plus en cours.")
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
                    if kind not in ("ARRET", "CLARIFY"):
                        self.remember(txt, answer, sid == self.seq)
                    if kind == "INFO" and sid in self.progress:
                        await self.say("part", id=sid, text=answer, role="voice")
                        self.queue_speech(sid, answer, t, "progress")
                    else:
                        await self.immediate(sid, answer, t)
                if kind not in ("PAUSE", "ARRET", "QUEUE") and sid == self.seq and job.running:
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
                if valid and routed in ("QUEUE", "PAUSE"):
                    self.playback.defer(passage)
                elif (
                    valid
                    and routed not in ("PAUSE", "ARRET", "MUET")
                    and result != locals().get("answer")
                ):
                    if not passage.started:
                        for segment in self.split(result, True):
                            self.queue_speech(sid, Segment(segment, passage), t)
                else:
                    self.playback.discard(passage)
            if (
                locals().get("kind") == "PAUSE"
                and sid == self.seq
                and self.talking(sid)
                and cancel == self.cancel
            ):
                self.playback.pause(sid)
            if (
                cancel == self.cancel
                and job.cancel == cancel
                and locals().get("kind")
                in ("INFO", "QUESTION", "DETAIL", "INCONNU", "BOTH", "STEER", "CLARIFY", "VOIX")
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
                job.generating = 0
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
                    if name == "skill" and sl.lang() in ("fr", "en"):
                        skill = label.partition(" · ")[2]
                        if sl.lang() == "fr":
                            line = "OpenCode a chargé " + (skill or "une compétence") + "."
                        else:
                            line = "OpenCode loaded " + (skill or "a skill") + "."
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
                        self.queue_speech(audible, Segment(seg, passage), job.start)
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
                    if passage is not None:
                        passage.text = job.visible
                    if self.talking(audible):
                        for seg in self.split(buf, True):
                            self.queue_speech(audible, Segment(seg, passage), job.start)
                    elif passage is not None and passage.started:
                        pass
                    elif job.visible and self.seq in self.side_ids and self.seq > job.id:
                        if self.want and self.playback.retain(passage):
                            self.done_pending = (job, self.seq, passage)
                    elif job.visible and self.talking(job.voice) and audible != job.voice:
                        if not self.playback.retain(passage):
                            passage = self.playback.begin(job.id)
                            passage.text = job.visible
                        for segment in self.split(job.visible, True):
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
            job.success = job.cancel == self.cancel and not job.aborted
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
            await self.say("worker", running=False, id=job.id)
            if self.form and self.form[-1] is job:
                field, index, _, _ = self.form
                choices = field["fields"][index].get("options", [])
                self.expired_field = (
                    time.monotonic() + 15,
                    {norm(x["label"]) for x in choices or []},
                )
                self.form = None
            self.last_visible, self.last_visible_seq = job.visible or "", self.seq
            if job.success and job.visible and job.calls.serial:
                self.recent_work = {
                    "instruction": clip(safe(job.text), 224),
                    "result": clip(safe(job.visible), 480),
                    "caller": "OpenCode",
                }
            self.forms.clear()
            await self.final(job.id, agent=ms(job.start))
