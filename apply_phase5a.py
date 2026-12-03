"""
apply_phase5a.py — Path A: LLM-as-judge weighted voting (free Groq tier).

- Adds JudgeVerifier to core/answer_verifiers.py
- Adds evaluate_candidates_with_judge to core/openr_verifier.py
- Wires orchestrator._generate to the async judge path
- Uses vendor/openr/vote_utils._agg_orm_vote (inline fallback if absent)
- Fires only when >1 cluster (0 extra API calls on easy queries)
- NEO_NO_JUDGE=1 disables at runtime

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5a.py
"""

import ast
import pathlib
import re
import shutil
import time

ROOT = pathlib.Path.cwd()
VERIFIERS = ROOT / "core" / "answer_verifiers.py"
VERIFIER  = ROOT / "core" / "openr_verifier.py"
ORCH      = ROOT / "core" / "orchestrator.py"

for p in (VERIFIERS, VERIFIER, ORCH):
    if not p.exists():
        print(f"ERROR: {p} not found. Run from C:\\Neo AI\\")
        raise SystemExit(1)

vote_utils = ROOT / "vendor" / "openr" / "vote_utils.py"
print(f"Files OK. vote_utils.py present: {vote_utils.exists()}")
if not vote_utils.exists():
    print("  NOTE: JudgeVerifier will use inline sum fallback instead of _agg_orm_vote.")

ts = int(time.time())

# =====================================================================
# STEP 1 — add JudgeVerifier to core/answer_verifiers.py
# =====================================================================
av_src = VERIFIERS.read_text(encoding="utf-8")

if "class JudgeVerifier" in av_src:
    print("\n[1/3] answer_verifiers.py: JudgeVerifier already present — skip")
else:
    judge_class = r'''

class JudgeVerifier:
    """Cluster candidates; if >1 cluster, ask a free LLM to score each rep
    and pick the winner via ORM-style sum-of-scores voting."""

    def __init__(self, hybrid_verifier, extractor):
        self._hybrid = hybrid_verifier
        self._extract = extractor

    async def evaluate_async(self, raw_responses, query, llm_router):
        clusters = self._hybrid.cluster(raw_responses)
        clusters.sort(key=lambda c: (-len(c["idx"]), c["idx"][0]))

        if len(clusters) == 1:
            best_i = clusters[0]["idx"][0]
            return {
                "best_response": raw_responses[best_i],
                "final_answer": self._extract(raw_responses[best_i]),
                "strategy_used": self._hybrid.name_for(raw_responses),
                "cluster_count": 1,
                "scores": None,
            }

        reps = [raw_responses[c["idx"][0]] for c in clusters]

        scores = None
        try:
            import asyncio as _a
            scores = await _a.wait_for(
                self._score_async(query, reps, llm_router),
                timeout=45.0,
            )
        except Exception as e:
            print(f"[Judge] scoring failed ({type(e).__name__}): {e}")

        if not scores or len(scores) != len(reps):
            best_idx = 0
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

        return {
            "best_response": reps[best_idx],
            "final_answer": self._extract(reps[best_idx]),
            "strategy_used": "JUDGE_WEIGHTED_" + self._hybrid.name_for(raw_responses),
            "cluster_count": len(clusters),
            "scores": scores,
        }

    async def _score_async(self, query, candidates, llm_router):
        import json
        import re

        prompt = (
            "You are grading AI-generated answers to the question below. "
            "Score each answer from 0 to 10 for correctness and completeness. "
            "Return ONLY a JSON array of integers, no explanation. "
            "Example: [8, 5, 9]\n\n"
            f"Question: {query[:2000]}\n\n"
        )
        for i, cand in enumerate(candidates, 1):
            prompt += f"Answer {i}: {cand[:1500]}\n\n"
        prompt += "Scores (JSON array only):"

        result = await llm_router.generate(
            system_prompt="You are a strict, fair grader. Reply with a JSON array of integers only.",
            user_prompt=prompt,
            task_type="general",
            temperature=0.0,
            max_tokens=64,
            retries=1,
        )

        if not result or result.startswith("[Error]"):
            raise ValueError(f"judge call failed: {(result or '')[:100]}")

        text = result.strip()
        if "```" in text:
            text = re.sub(r"```[a-z]*", "", text).replace("```", "").strip()
        m = re.search(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]", text)
        if not m:
            raise ValueError(f"no JSON array in: {text[:200]}")
        arr = json.loads(m.group(0))
        if len(arr) != len(candidates):
            raise ValueError(f"expected {len(candidates)} scores, got {len(arr)}")
        return [int(x) for x in arr]
'''
    new_av = av_src.rstrip() + judge_class
    try:
        ast.parse(new_av)
    except SyntaxError as e:
        print(f"ERROR: step 1 would break syntax at line {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    shutil.copy2(VERIFIERS, VERIFIERS.parent / (VERIFIERS.name + f".bak_phase5a_{ts}"))
    VERIFIERS.write_text(new_av, encoding="utf-8")
    print("\n[1/3] answer_verifiers.py: appended JudgeVerifier")

# =====================================================================
# STEP 2 — add evaluate_candidates_with_judge to core/openr_verifier.py
# =====================================================================
ov_src = VERIFIER.read_text(encoding="utf-8")

if "evaluate_candidates_with_judge" in ov_src:
    print("\n[2/3] openr_verifier.py: method already present — skip")
else:
    new_method = r'''
    async def evaluate_candidates_with_judge(self, raw_responses, query="", llm_router=None):
        """Async hybrid-cluster + optional LLM judge (free Groq tier).

        Only fires an extra judge call when clustering leaves >1 cluster.
        Set NEO_NO_JUDGE=1 to disable at runtime.
        """
        import os
        if os.getenv("NEO_NO_JUDGE") == "1":
            return self.evaluate_candidates(raw_responses)

        extracted = [self.extract_final_answer(r) for r in raw_responses]

        try:
            from core.answer_verifiers import (
                MathVerifier as _MV,
                ProseVerifier as _PV,
                HybridVerifier as _HV,
                JudgeVerifier as _JV,
            )
        except ImportError as e:
            print(f"[OpenR] judge path unavailable ({e}); falling back to sync")
            return self.evaluate_candidates(raw_responses)

        _hv = _HV(_MV(self._math_equal_fn), _PV(), self.extract_final_answer)

        if llm_router is None or not query:
            clusters = _hv.cluster(raw_responses)
            clusters.sort(key=lambda c: (-len(c["idx"]), c["idx"][0]))
            best_i = clusters[0]["idx"][0]
            return {
                "best_response": raw_responses[best_i],
                "final_answer": extracted[best_i],
                "strategy_used": _hv.name_for(raw_responses),
                "all_candidates": raw_responses,
            }

        _jv = _JV(_hv, self.extract_final_answer)
        result = await _jv.evaluate_async(raw_responses, query, llm_router)
        result["all_candidates"] = raw_responses
        return result

'''
    marker = "    def evaluate_candidates("
    idx = ov_src.find(marker)
    if idx < 0:
        print("ERROR: could not find 'def evaluate_candidates(' in openr_verifier.py")
        raise SystemExit(1)
    new_ov = ov_src[:idx] + new_method + ov_src[idx:]
    try:
        ast.parse(new_ov)
    except SyntaxError as e:
        print(f"ERROR: step 2 would break syntax at line {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    shutil.copy2(VERIFIER, VERIFIER.parent / (VERIFIER.name + f".bak_phase5a_{ts}"))
    VERIFIER.write_text(new_ov, encoding="utf-8")
    print("\n[2/3] openr_verifier.py: added evaluate_candidates_with_judge")

# =====================================================================
# STEP 3 — wire orchestrator._generate to the async judge path
# =====================================================================
oc_src = ORCH.read_text(encoding="utf-8")

if "evaluate_candidates_with_judge" in oc_src:
    print("\n[3/3] orchestrator.py: already wired — skip")
else:
    pat = re.compile(
        r'(?P<ind>[ \t]+)verdict = self\.openr_verifier\.evaluate_candidates\(candidates\)'
    )
    m = pat.search(oc_src)
    if not m:
        print("ERROR: could not find 'verdict = self.openr_verifier.evaluate_candidates(candidates)'")
        raise SystemExit(1)
    ind = m.group("ind")
    replacement = (
        f'{ind}_judge_query = prompt\n'
        f'{ind}if "Respond concisely" in _judge_query:\n'
        f'{ind}    _judge_query = _judge_query.split("Respond concisely")[0].strip()\n'
        f'{ind}verdict = await self.openr_verifier.evaluate_candidates_with_judge(\n'
        f'{ind}    candidates, query=_judge_query, llm_router=self.llm\n'
        f'{ind})'
    )
    new_oc = oc_src[:m.start()] + replacement + oc_src[m.end():]
    try:
        ast.parse(new_oc)
    except SyntaxError as e:
        print(f"ERROR: step 3 would break syntax at line {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    shutil.copy2(ORCH, ORCH.parent / (ORCH.name + f".bak_phase5a_{ts}"))
    ORCH.write_text(new_oc, encoding="utf-8")
    print("\n[3/3] orchestrator.py: wired to evaluate_candidates_with_judge")

print("\n=== Phase 5a applied ===")
print(f"\nBackups: *.bak_phase5a_{ts}")
print("\nTest:")
print("  cd 'C:\\Neo AI'")
print("  C:\\Neo312\\Scripts\\python.exe launcher.py")
print("\nAt '>' prompt:")
print("  agent explain why the sky is blue but sunsets are red")
print("\nExpected log line:")
print("  [OpenR] selected best of 3 via JUDGE_WEIGHTED_SEMANTIC_MAJORITY_VOTE")
print("\nDisable at runtime: $env:NEO_NO_JUDGE = '1'")