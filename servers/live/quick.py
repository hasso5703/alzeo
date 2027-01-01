
"""Isolated intent choice on the loaded Nano, without generating tool arguments."""
import asyncio as a, math
import aiohttp
from voiceagent import PROXY_SSL, key, MODEL, BASE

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


class Decider:
    def __init__(self):
        self.alpha = None
        self.backoff = 0.0
        self.pending = a.Semaphore(3)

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
        """The letters' tokens, then two sentences through the router: a wrong answer leaves the router off."""
        import router

        self.alpha = None
        try:
            self.alpha = await ids(h)
            for card, s, k in [(router.IDLE, "Salut, ça va ?", "TALK"),
                               (router.working("Réalisation d’une page", "J’écris la page."), "Mets un fond jaune sur la page.", "ADD")]:
                # This runs beside the first agent prefill: the interactive deadline could expire before Nano answers.
                label, _ = await self.infer(h, router.prompt("fr", [], card, s)[0], router.LETTERS, timeout=12)
                if label != k:
                    raise ValueError("warm check")
        except Exception:
            self.alpha = None
        return bool(self.alpha)


decider = Decider()
