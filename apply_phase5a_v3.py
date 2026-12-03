"""
apply_phase5a_v3.py — Path A final fix.

Uses llama-3.1-8b-instant (non-reasoning) for the judge.
Direct Groq/OpenRouter HTTP with real timeouts.
Raw strings throughout to prevent escape mangling.

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5a_v3.py
"""

import ast
import pathlib
import re
import shutil
import time

ROOT = pathlib.Path.cwd()
AV   = ROOT / "core" / "answer_verifiers.py"

if not AV.exists():
    print(f"ERROR: {AV} not found. Run from C:\\Neo AI\\")
    raise SystemExit(1)

src = AV.read_text(encoding="utf-8")
ts = int(time.time())

# ============================================================
# Replace JudgeVerifier entirely (raw string — no escapes)
# ============================================================
if "class JudgeVerifier" not in src:
    print("ERROR: JudgeVerifier not found. Run apply_phase5a.py first.")
    raise SystemExit(1)

m = re.search(r"class JudgeVerifier\b.*?(?=\nclass |\Z)", src, re.DOTALL)
if not m:
    print("ERROR: could not isolate JudgeVerifier block")
    raise SystemExit(1)

new_judge = r'''class JudgeVerifier:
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
                        "model": "llama-3.1-8b-instant",
                        "messages": [
                            {"role": "system", "content": "You score answers. Reply with a JSON array of integers only."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.0,
                        "max_tokens": 100,
                    },
                    timeout=5,
                )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"].get("content", "")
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
                        "model": "google/gemini-2.5-flash-preview:free",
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
'''

new_src = src[:m.start()] + new_judge + src[m.end():]

# ============================================================
# Fix _looks_math if still broken (idempotent)
# ============================================================
old_looks = re.search(
    r"    def _looks_math\(self, response\):\n.*?(?=\n    def |\nclass |\Z)",
    new_src, re.DOTALL,
)
if old_looks and "math_strong" not in old_looks.group(0):
    new_looks = r'''    def _looks_math(self, response):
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
'''
    new_src = new_src[:old_looks.start()] + new_looks + new_src[old_looks.end():]
    print("[2/2] _looks_math rewritten")

# ============================================================
# Syntax check
# ============================================================
try:
    ast.parse(new_src)
except SyntaxError as e:
    print(f"ERROR: line {e.lineno}: {e.text!r}")
    print("File NOT modified, backup preserved")
    raise SystemExit(1)

backup = AV.parent / (AV.name + f".bak_phase5a_v3_{ts}")
shutil.copy2(AV, backup)
AV.write_text(new_src, encoding="utf-8")
print(f"[1/2] JudgeVerifier replaced (uses llama-3.1-8b-instant)")
print(f"\n=== Phase 5a v3 applied ===")
print(f"Backup: {backup.name}")