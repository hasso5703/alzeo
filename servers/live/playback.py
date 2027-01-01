"""Track spoken delivery independently of text streaming or TTS completion."""

from collections import deque
from dataclasses import dataclass


@dataclass(eq=False)
class Passage:
    turn: int
    text: str = ""
    started: bool = False
    token: int = 0
    obsolete: bool = False


class Segment(str):
    """Like a normal TTS sentence, but with a reference to its public worker answer."""

    def __new__(cls, value, passage):
        v = super().__new__(cls, value)
        v.passage = passage
        return v


class Playback:
    def __init__(self):
        self.open = {}
        self.serials = {}
        self.waiting = deque()
        # A microphone interruption may arrive between two streamed sentences.
        # These passages cannot play yet. Wait for the worker's final text.
        self.finishing = set()
        self.pending_ack = {}
        self.counter = 0

    def begin(self, turn):
        self.counter += 1
        x = Passage(turn, token=self.counter)
        self.open[x] = None
        return x

    def retain(self, item):
        """Keep a result that completed while a follow-up was being routed.

        A cut can drop an incomplete passage from the player before the
        final text arrives. Track this exact passage for the next cut too.
        """
        if item is not None and not item.started and not item.obsolete and item.text.strip():
            self.finishing.discard(item)
            self.open[item] = None
            return True
        return False

    def defer(self, item):
        """Postpone an unheard answer until the user's current turn permits it."""
        if (item in self.finishing or item in self.open) and self.retain(item):
            self.open.pop(item)
            self.waiting.append(item)

    def drop_waiting(self):
        """A stop: nothing deferred from the stopped work is said later (the next status question replayed it with
        "Voici ma réponse.": CodeRabbit review of v1.79.0). Its text stays on screen."""
        for item in list(self.waiting) + list(self.finishing):
            self.discard(item)
        self.waiting.clear()

    def sent(self, serial, text):
        item = getattr(text, "passage", None)
        if item is not None and item in self.open and not item.started:
            self.serials[serial] = item

    def discard(self, item):
        """A corrected text invalidates its own clips, never another answer."""
        item.obsolete = True
        self.finishing.discard(item)
        self.open.pop(item, None)
        self.serials = {k: v for k, v in self.serials.items() if v is not item}
        self.pending_ack = {k: v for k, v in self.pending_ack.items() if v is not item}

    def played(self, serial):
        item = self.serials.pop(serial, None) or self.pending_ack.pop(serial, None)
        if item is not None:
            item.started = True
            self.finishing.discard(item)
            self.pending_ack = {k: v for k, v in self.pending_ack.items() if v is not item}
            self.open.pop(item, None)
            self.serials = {k: v for k, v in self.serials.items() if v is not item}

    def interrupt(self, preserve):
        # Only recover a complete answer which never began. Playing or decoding
        # on the server is not evidence that the browser played a single sample.
        if preserve:
            for x in self.open:
                if x.started or x.obsolete:
                    continue
                if x.text.strip():
                    self.waiting.append(x)
                else:
                    self.finishing.add(x)
            # A browser can acknowledge audio while we were processing
            # the interruption. Honour the old serial until the replay starts.
            self.pending_ack.update(self.serials)
            waiting = self.finishing.union(self.waiting)
            self.pending_ack = {k: v for k, v in self.pending_ack.items() if v in waiting}
        else:
            self.finishing.clear()
            self.waiting.clear()
            self.pending_ack.clear()
        self.open.clear()
        self.serials.clear()

    def ready(self):
        return any(not x.started and not x.obsolete for x in self.waiting)

    def resume(self):
        while self.waiting:
            x = self.waiting.popleft()
            self.pending_ack = {k: v for k, v in self.pending_ack.items() if v is not x}
            if x.started or x.obsolete:
                continue
            self.open[x] = None
            yield x
