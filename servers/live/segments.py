"""Continuous utterances. Check each sample once, commit only the complete turn."""

import asyncio
import numpy as np
from dataclasses import dataclass

# One frame is 32 ms. There is always at least a second of speech left
# after an internal cut, so a pause can't strand the last word by itself.
MIN = 445
TARGET = 622
FORCE = 828
MARGIN = 38


@dataclass
class Part:
    count: int
    result: asyncio.Future


def boundary(frames, words, offset):
    """Prefer a gap between draft words, refine it using the actual waveform."""
    n = len(frames)
    if n < TARGET or n % 12 and n < FORCE:
        return None
    lo, hi = MIN, n - MARGIN
    if hi <= lo:
        return None
    # Prefer low-energy gaps, away from word centers and not just silent
    # samples at a zero crossing. Speech timestamps inform cuts, never text.
    piece = np.asarray(frames[lo - 1 : hi + 1])
    energy = np.einsum("ij,ij->i", piece, piece) / piece.shape[1]
    between = energy[:-1] + energy[1:]
    score = between.copy()
    quiet = float(np.percentile(energy, 72))
    for w in words:
        begin = int(round(w.get("start", 0) / 0.032)) - offset - lo
        end = int(round(w.get("end", 0) / 0.032)) - offset - lo
        if begin >= len(score):
            break
        if end > 0 and begin + 1 < end:
            score[max(0, begin + 1) : min(end, len(score))] += quiet * 0.18
    i = int(np.argmin(score))
    if n < FORCE and between[i] > max(0.000006, quiet * 0.035):
        return None
    return lo + i


def proposal(words, start, stop=None):
    """Only a draft for the verifier. Time is relative to the original stream."""
    return " ".join(
        w["text"]
        for w in words
        if (w.get("start", 0) + w.get("end", 0)) / 2 >= start * 0.032
        and (stop is None or (w.get("start", 0) + w.get("end", 0)) / 2 < stop * 0.032)
    )


def pack(frames, left=False, right=False):
    x = np.concatenate(frames)
    if left or right:
        x = np.pad(x, (1600 * int(left), 1600 * int(right)))
    return x


async def join(parts, tail):
    if not parts:
        return tail
    if not tail or not tail.strip():
        return None
    try:
        # Never dispatch a suffix if a segment was lost or timed out.
        texts = await asyncio.wait_for(
            asyncio.gather(*(p.result for p in parts), return_exceptions=True), timeout=4
        )
    except TimeoutError:
        return None
    if not all(isinstance(s, str) and s.strip() for s in texts):
        return None
    return " ".join(s.strip() for s in (*texts, tail))
