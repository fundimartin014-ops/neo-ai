"""
apply_phase5a_v2.py — Path A bug fixes.

1. JudgeVerifier uses direct Groq/OpenRouter calls (5-8s timeout, no fallback chain).
2. Forgiving JSON parser handles truncated / unmarked responses.
3. Honest labels (JUDGE_FAILED_* vs JUDGE_WEIGHTED_*).
4. Fix HybridVerifier._looks_math so prose with \\boxed{} is not misclassified as math.

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5a_v2.py
"""

import ast
import pathlib
import re
import shutil
import time

ROOT = pathlib.Path.cwd()
AV   = ROOT / "core" / "answer_verifiers.py"

for p in (AV,):
    if not p.exists():
        print(f"ERROR: {p} not found. Run from C:\\Neo AI\\")
        raise SystemExit(1)

src = AV.read_text(encoding="utf-8")
ts = int(time.time())

# =====================================================================
# 1. Replace JudgeVerifier entirely
# =====================================================================
if "class JudgeVerifier" not in src:
    print("ERROR: JudgeVerifier not found in answer_verifiers.py")
    print("       Did apply_phase5a.py run? Run it first, then this patch.")
    raise SystemExit(1)

judge_pattern = re.compile(
    r"class JudgeVerifier\b.*?(?=\nclass |\Z)",
    re.DOTALL,
)
m = judge_pattern.search(src)
if not m:
    print("ERROR: could not isolate JudgeVerifier block")
    raise SystemExit(1)

new_judge = '''class JudgeVerifier:
    """Cluster candidates; if >1 cluster, ask a free LLM to score each rep.
    Uses direct HTTP to Groq (5s) then OpenRouter (8s) — NOT the fallback chain,
    so failure is fast and doesn't drain the user-query budget."""

    def __init__(self, hybrid_verifier, extractor):
        self._hybrid = hybrid_verifier
        self._extract = extractor

    async def evaluate_async(self, raw_responses, query, llm_router=None):
        """llm_router is accepted for signature compatibility but unused.
        The judge always calls a specific provider directly."""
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

        return {
            "best_response": reps[best_idx],
            "final_answer": self._extract(reps[best_idx]),
            "strategy_used": label,
            "cluster_count": len(clusters),
            "scores": scores,
        }

    async def _score_async(self, query, candidates):
        """Try Groq (5s) then OpenRouter (8s). Returns list[int] or None."""
        import asyncio

        prompt = self._build_prompt(query, candidates)

        text = await self._call_groq(prompt)
        if text:
            scores = self._parse_scores(text, len(candidates))
            if scores:
                return scores
            print(f"[Judge] groq output unparseable: {text[:80]!r}")

        text = await self._call_openrouter(prompt)
        if text:
            scores = self._parse_scores(text, len(candidates))
            if scores:
                return scores
            print(f"[Judge] openrouter output unparseable: {text[:80]!r}")

        return None

    def _build_prompt(self, query, candidates):
        parts = [
            "You are grading AI answers to the question below.",
            "Score each answer from 0 (wrong/incomplete) to 10 (correct/complete).",
            "Reply ONLY with a JSON array of integers, one per answer, no explanation.",
            "",
            f"Question: {query[:1500]}",
            "",
        ]
        for i, cand in enumerate(candidates, 1):
            parts.append(f"Answer {i}:\n{cand[:1200]}")
            parts.append("")
        parts.append("Scores (example: [8, 5, 9]):")
        return "\\n".join(parts)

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
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "openai/gpt-oss-120b",
                        "messages": [
                            {"role": "system", "content": "Reply with a JSON array of integers only."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.2,
                        "max_tokens": 128,
                    },
                    timeout=5,
                )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"]
                print(f"[Judge] groq HTTP {r.status_code}")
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
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "HTTP-Referer": "https://neo-ai.local",
                        "X-Title": "Neo AI",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "google/gemini-2.5-flash-preview:free",
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2,
                        "max_tokens": 128,
                    },
                    timeout=8,
                )
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]["content"]
                print(f"[Judge] openrouter HTTP {r.status_code}")
                return None
            except Exception as e:
                print(f"[Judge] openrouter exception: {type(e).__name__}: {e}")
                return None

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _sync)

    def _parse_scores(self, text, expected_count):
        """Forgiving parser: accepts [10,9,8] | [10, | 10, 9, 8 | Scores: [10,8]"""
        if not text:
            return None
        nums = re.findall(r"\\b(\\d{1,2})\\b", text)
        if len(nums) < expected_count:
            return None
        scores = [int(x) for x in nums[:expected_count]]
        if any(x < 0 or x > 10 for x in scores):
            return None
        return scores
'''
new_src = src[:m.start()] + new_judge + src[m.end():]

# =====================================================================
# 2. Fix HybridVerifier._looks_math
# =====================================================================
old_looks_math = re.compile(
    r"    def _looks_math\(self, response\):\n"
    r".*?(?=\n    def |\nclass |\Z)",
    re.DOTALL,
)
new_looks_math = '''    def _looks_math(self, response):
        """True if the extracted answer looks like a math expression."""
        ans = (self._extract(response) or "").strip()
        if not ans or len(ans) > 120:
            return False
        # Strong math signals — actual operators, not formatting
        if any(s in ans for s in ("\\\\frac", "\\\\sqrt", "\\\\int", "\\\\sum",
                                   "\\\\pi", "\\\\cdot", "\\\\times", "^")):
            return True
        # Weak: short answer, mostly digits
        if len(ans) < 20 and any(ch.isdigit() for ch in ans):
            if not any(c.isalpha() for c in ans) or ans.count(" ") < 3:
                return True
        return False
'''
if old_looks_math.search(new_src):
    new_src = old_looks_math.sub(new_looks_math, new_src, count=1)
    print("[2/2] answer_verifiers.py: fixed HybridVerifier._looks_math")
else:
    print("WARNING: could not find _looks_math to replace — check file manually")

# =====================================================================
# 3. Syntax check and write
# =====================================================================
try:
    ast.parse(new_src)
except SyntaxError as e:
    print(f"ERROR: patched source does not parse: line {e.lineno}: {e.text!r}")
    print("Backup preserved, file NOT modified.")
    raise SystemExit(1)

backup = AV.parent / (AV.name + f".bak_phase5a_v2_{ts}")
shutil.copy2(AV, backup)
AV.write_text(new_src, encoding="utf-8")
print(f"\n[1/2] answer_verifiers.py: JudgeVerifier replaced")
print(f"\n=== Phase 5a v2 applied ===")
print(f"Backup: {backup.name}")
print()
print("Restart Neo and retest:")
print("  agent explain the difference between mitosis and meiosis")
print("  agent If a farmer has 17 sheep and all but 9 die, how many are left?")
print("  agent integrate x^2 * e^x dx")
print()
print("Expected: JUDGE_WEIGHTED_* on success, JUDGE_FAILED_* on failure")
print("(not silently 'JUDGE_WEIGHTED' when the judge actually failed)")