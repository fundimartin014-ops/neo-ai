"""
core/answer_verifiers.py

Answer-equivalence verifiers for OpenRVerifier.

- MathVerifier: symbolic equality via vendored OpenR latex2sympy + grader
- ProseVerifier: string-similarity clustering (difflib + token Jaccard)
- HybridVerifier: auto-detect math vs prose per query and delegate
"""

import difflib
import re


class MathVerifier:
    def __init__(self, math_equal_fn):
        self._math_equal = math_equal_fn  # callable(a, b) -> bool, may be None

    def name(self):
        return "SYMBOLIC_MAJORITY_VOTE" if self._math_equal else "STRING_MAJORITY_VOTE"

    def _eq(self, a, b):
        if self._math_equal is None:
            return (a or "").strip() == (b or "").strip()
        import concurrent.futures as _cf
        try:
            with _cf.ThreadPoolExecutor(max_workers=1) as pool:
                return bool(
                    pool.submit(self._math_equal, a, b, False, True, False)
                    .result(timeout=5.0)
                )
        except _cf.TimeoutError:
            return (a or "").strip() == (b or "").strip()
        except Exception:
            return (a or "").strip() == (b or "").strip()

    def cluster(self, answers):
        clusters = []
        for i, ans in enumerate(answers):
            placed = False
            for c in clusters:
                if self._eq(ans, c["rep"]):
                    c["idx"].append(i)
                    placed = True
                    break
            if not placed:
                clusters.append({"rep": ans, "idx": [i]})
        return clusters


class ProseVerifier:
    def __init__(self, threshold=0.72, sig_chars=400):
        self.threshold = threshold
        self.sig_chars = sig_chars

    def name(self):
        return "SEMANTIC_MAJORITY_VOTE"

    def _signature(self, text):
        text = (text or "").strip()
        if not text:
            return ""
        try:
            sentences = re.split(r"(?<=[.!?])\s+", text)
        except Exception:
            sentences = [text]
        if sentences:
            last = sentences[-1].strip()
            if len(last) < 20 and len(sentences) > 1:
                last = (sentences[-2].strip() + " " + last).strip()
            return last[: self.sig_chars]
        return text[-self.sig_chars :]

    def _similarity(self, a, b):
        if not a or not b:
            return 0.0
        ta = set(a.lower().split())
        tb = set(b.lower().split())
        union = ta | tb
        jac = (len(ta & tb) / len(union)) if union else 0.0
        seq = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
        return 0.55 * jac + 0.45 * seq

    def cluster(self, answers):
        sigs = [self._signature(a) for a in answers]
        clusters = []
        for i, sig in enumerate(sigs):
            placed = False
            for c in clusters:
                if self._similarity(sig, c["rep"]) >= self.threshold:
                    c["idx"].append(i)
                    placed = True
                    break
            if not placed:
                clusters.append({"rep": sig, "idx": [i]})
        return clusters


class HybridVerifier:
    _MATH_SIGNALS = (
        "\\", "^", "{", "}", "=", "frac", "sqrt", "pi", "int", "sum", "cdot", "times",
    )

    def __init__(self, math_verifier, prose_verifier, extractor):
        self._math = math_verifier
        self._prose = prose_verifier
        self._extract = extractor

    def _looks_math(self, response):
        """True if the extracted answer looks like math (not prose)."""
        ans = (self._extract(response) or "").strip()
        if not ans or len(ans) > 120:
            return False
        # strong math signals: operators only, not formatting
        math_strong = ("^", "frac", "sqrt", "int", "sum", "pi", "cdot", "times")
        if any(s in ans for s in math_strong):
            return True
        # short pure-number answers (e.g. "9", "42", "3.14")
        if len(ans) < 15 and ans.replace(".", "").replace("-", "").replace(",", "").isdigit():
            return True
        return False

    def _choose(self, raw_responses):
        math_count = sum(1 for r in raw_responses if self._looks_math(r))
        return self._math if math_count >= 2 else self._prose

    def name_for(self, raw_responses):
        return self._choose(raw_responses).name()

    def cluster(self, raw_responses):
        return self._choose(raw_responses).cluster(raw_responses)

class JudgeVerifier:
    """Cluster candidates; if >1 cluster, ask a non-reasoning LLM to score
    each rep. Direct HTTP (Groq 5s, then OpenRouter 8s) — no fallback chain."""

    def __init__(self, hybrid_verifier, extractor):
        self._hybrid = hybrid_verifier
        self._extract = extractor

    async def evaluate_async(self, raw_responses, query, llm_router=None):
        clusters = self._hybrid.cluster(raw_responses)
        clusters.sort(key=lambda c: (-len(c["idx"]), c["idx"][0]))
        verifier_name = self._hybrid.name_for(raw_responses)

        if len(clusters) == 1:
            best_i = clusters[0]["idx"][0]
            return {
                "best_response": raw_responses[best_i],
                "final_answer": self._extract(raw_responses[best_i]),
                "strategy_used": verifier_name,
                "cluster_count": 1,
                "scores": None,
            }

        reps = [raw_responses[c["idx"][0]] for c in clusters]
        scores = await self._score_async(query, reps)

        if not scores or len(scores) != len(reps):
            best_idx = 0
            label = "JUDGE_FAILED_" + verifier_name
        else:
            winner = None
            try:
                from vote_utils import _agg_orm_vote
                winner = _agg_orm_vote(reps, scores)
            except Exception:
                sums = {}
                for rep, s in zip(reps, scores):
                    sums[rep] = sums.get(rep, 0) + s
                winner = max(sums, key=sums.get)
            best_idx = reps.index(winner) if winner in reps else 0
            label = "JUDGE_WEIGHTED_" + verifier_name

        print(f"[Judge] cluster_count={len(clusters)} scores={scores} -> {label}")
        return {
            "best_response": reps[best_idx],
            "final_answer": self._extract(reps[best_idx]),
            "strategy_used": label,
            "cluster_count": len(clusters),
            "scores": scores,
        }

    async def _score_async(self, query, candidates):
        import asyncio
        prompt = self._build_prompt(query, candidates)

        text = await self._call_groq(prompt)
        if text:
            scores = self._parse_scores(text, len(candidates))
            if scores:
                return scores
            print(f"[Judge] groq unparseable: {text[:100]!r}")

        text = await self._call_openrouter(prompt)
        if text:
            scores = self._parse_scores(text, len(candidates))
            if scores:
                return scores
            print(f"[Judge] openrouter unparseable: {text[:100]!r}")

        return None

    def _build_prompt(self, query, candidates):
        parts = [
            "You are grading AI answers to a question.",
            "Score each answer from 0 (wrong/incomplete) to 10 (correct/complete).",
            "Reply with ONLY a JSON array of integers, one per answer.",
            "",
            f"Question: {query[:1500]}",
            "",
        ]
        for i, cand in enumerate(candidates, 1):
            parts.append(f"Answer {i}:")
            parts.append(cand[:1200])
            parts.append("")
        parts.append("Scores (JSON array only, example: [10, 8, 5]):")
        return "\n".join(parts)

    async def _call_groq(self, prompt):
        import asyncio
        import os
        import requests

        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if not api_key:
            return None

        def _sync():
            try:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}",
                             "Content-Type": "application/json"},
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": "You score answers. Reply with a JSON array of integers only."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.0,
                        "max_tokens": 300,
                    },
                    timeout=5,
                )
                if r.status_code == 200:
                    msg = r.json()["choices"][0]["message"]
                    content = (msg.get("content") or "").strip()
                    if not content:
                        content = (msg.get("reasoning") or "").strip()
                    return content
                print(f"[Judge] groq HTTP {r.status_code}: {r.text[:120]}")
                return None
            except Exception as e:
                print(f"[Judge] groq exception: {type(e).__name__}: {e}")
                return None

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _sync)

    async def _call_openrouter(self, prompt):
        import asyncio
        import os
        import requests

        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            return None

        def _sync():
            try:
                r = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}",
                             "HTTP-Referer": "https://neo-ai.local",
                             "X-Title": "Neo AI",
                             "Content-Type": "application/json"},
                    json={
                        "model": "google/gemini-2.0-flash-exp:free",
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.0,
                        "max_tokens": 100,
                    },
                    timeout=8,
                )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"].get("content", "")
                print(f"[Judge] openrouter HTTP {r.status_code}: {r.text[:120]}")
                return None
            except Exception as e:
                print(f"[Judge] openrouter exception: {type(e).__name__}: {e}")
                return None

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _sync)

    def _parse_scores(self, text, expected_count):
        if not text:
            return None
        nums = re.findall(r"\b(\d{1,2})\b", text)
        if len(nums) < expected_count:
            return None
        scores = [int(x) for x in nums[:expected_count]]
        if any(x < 0 or x > 10 for x in scores):
            return None
        return scores
