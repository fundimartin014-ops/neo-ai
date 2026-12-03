"""
core/beam_search.py — BeamReasoner for opt-in slow reasoning (--deep).

Classic beam search over partial reasoning traces:
  - Start: N independent full samples.
  - Each step: expand every non-complete beam by `expand_per_node` continuations.
  - Score all continuations with a cheap heuristic.
  - Keep top N. Repeat until all beams hit \boxed{} or max_depth.
  - Return final beams for clustering + judge.

Cost: N + max_depth * N * expand calls. With N=2, depth=4, expand=2 → ~18 calls.
Only used by `agent --deep`, never the default path.
"""

import re
from typing import List, Optional


_BOXED_RE = re.compile(r"\\boxed\{[^}]+\}")


class BeamReasoner:

    def __init__(self, llm_router, num_beams=2, max_depth=4, expand_per_node=2):
        self.llm = llm_router
        self.num_beams = num_beams
        self.max_depth = max_depth
        self.expand_per_node = expand_per_node

    def _is_complete(self, text: str) -> bool:
        t = text or ""
        return bool(_BOXED_RE.search(t)) or "final answer" in t.lower()

    def _score(self, text: str) -> float:
        t = text or ""
        s = 0.0
        if _BOXED_RE.search(t):
            s += 10.0
        if re.search(r"[=+\-*/^]", t):
            s += 2.0
        if re.search(r"\\frac|\\sqrt|\\int|\\sum", t):
            s += 3.0
        # Penalise runaway length (beam search often loops)
        if len(t) > 2000:
            s -= 5.0
        if len(t) < 40:
            s -= 3.0
        return s

    async def _expand_one(self, query: str, partial: str, system_prompt: str) -> str:
        try:
            continuation = await self.llm.generate(
                system_prompt=system_prompt,
                user_prompt=(
                    f"{query}\n\n"
                    f"--- Partial reasoning so far ---\n{partial}\n\n"
                    "Continue reasoning from where you left off. "
                    "When you reach a final answer, wrap it in \\boxed{}."
                ),
                task_type="reasoning",
                temperature=0.7,
                max_tokens=1024,
                retries=1,
            )
            if continuation and not continuation.startswith("[Error]"):
                return partial.rstrip() + "\n" + continuation.strip()
        except Exception:
            pass
        return partial

    async def search(self, query: str, system_prompt: str) -> List[str]:
        beams: List[str] = []
        for _ in range(self.num_beams):
            try:
                r = await self.llm.generate(
                    system_prompt=system_prompt,
                    user_prompt=query,
                    task_type="reasoning",
                    temperature=0.7,
                    max_tokens=2048,
                    retries=1,
                )
                if r and not r.startswith("[Error]"):
                    beams.append(r)
            except Exception:
                pass

        if not beams:
            return []

        for _ in range(self.max_depth):
            if all(self._is_complete(b) for b in beams):
                break
            expanded: List[str] = []
            for b in beams:
                if self._is_complete(b):
                    expanded.append(b)
                    continue
                for _ in range(self.expand_per_node):
                    expanded.append(await self._expand_one(query, b, system_prompt))
            scored = sorted(expanded, key=self._score, reverse=True)
            beams = scored[: self.num_beams]

        return beams