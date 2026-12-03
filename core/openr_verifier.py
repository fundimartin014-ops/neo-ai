from collections import Counter
from typing import List, Dict, Any

class OpenRVerifier:
    """
    Verifier logic ported from OpenR.
    Grades reasoning steps and selects the best candidate.
    """
    def __init__(self):
        # --- Phase 3: symbolic math grading (vendored OpenR grader) ---
        import sys as _sys
        from pathlib import Path as _Path
        
        _project_root = _Path(__file__).resolve().parent.parent
        _grader_dir = _project_root / "vendor" / "openr"
        _l2s_dir = _project_root / "vendor" / "openr" / "latex2sympy"
        
        for _d in (_grader_dir, _l2s_dir):
            if _d.exists() and str(_d) not in _sys.path:
                _sys.path.insert(0, str(_d))
        
        try:
            from grader import math_equal as _openr_math_equal
            self._math_equal_fn = _openr_math_equal
            self._grader_available = True
            print("[OpenR] symbolic math grader attached (latex2sympy + grader.py)")
        except Exception as _e:
            self._math_equal_fn = None
            self._grader_available = False
            print(f"[OpenR] symbolic grader unavailable ({_e.__class__.__name__}: {_e}); falling back to string vote")
        
        self.step_tag = "ки"

    def majority_vote(self, answers: List[str]) -> str:
        if not answers:
            return ""
        counts = Counter(answers)
        return max(counts, key=counts.get)

    def prm_min_max(self, x_list: List[str], v_list: List[List[float]]) -> str:
        """
        Takes the minimum score of each reasoning trace and picks the trace with the highest minimum.
        This prevents "lucky guesses" where the middle steps were flawed.
        """
        if not x_list or not v_list:
            return ""
        min_scores = [min(v) if v else -1.0 for v in v_list]
        best_idx = min_scores.index(max(min_scores))
        return x_list[best_idx]

    def extract_final_answer(self, text: str) -> str:
        """
        Robust answer extraction.

        Order of attempts:
          1. \\boxed{...}           -> the canonical form (we ask for this)
          2. 'answer is X' / '= X'  -> common conversational phrasing
          3. Last numeric token     -> fallback for arithmetic
          4. Short whole response   -> for one-liner answers
          5. Long whole response    -> original behavior (last resort)
        """
        import re
        t = (text or "").strip()
        if not t:
            return ""

        # 1. \boxed{...}
        m = re.search(r'\\boxed\{([^}]+)\}', t)
        if m:
            return m.group(1).strip()

        # 2. "answer is X", "= X", "there are X", "... is X."
        for pat in (
            r'(?:final\s+answer|answer)\s*(?:is|:)\s*([^\n\.]{1,40})',
            r'=\s*([^\n\.]{1,40})',
            r'(?:there\s+(?:are|will\s+be)|leaves?|remain)\s+([0-9]+)',
        ):
            m = re.search(pat, t, re.IGNORECASE)
            if m:
                cand = m.group(1).strip()
                # Keep it only if it's short and not empty
                if cand and len(cand) <= 40:
                    return cand

        # 3. Last standalone number (arithmetic fallback)
        nums = re.findall(r'\b\d+(?:\.\d+)?\b', t)
        if nums:
            return nums[-1]

        # 4./5. Whole response
        return t

    def _math_equal(self, a: str, b: str) -> bool:
        """Symbolic equality via vendored OpenR grader; falls back to string."""
        if self._math_equal_fn is None:
            return (a or "").strip() == (b or "").strip()
        import concurrent.futures as _cf
        try:
            with _cf.ThreadPoolExecutor(max_workers=1) as pool:
                return bool(pool.submit(
                    self._math_equal_fn, a, b, False, True, False
                ).result(timeout=5.0))
        except _cf.TimeoutError:
            print(f"[OpenR] math_equal timeout on {a[:20]!r} vs {b[:20]!r}; using string compare")
            return (a or "").strip() == (b or "").strip()
        except Exception:
            return (a or "").strip() == (b or "").strip()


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

    def evaluate_candidates(self, raw_responses, step_scores=None):
        """
        Cluster candidates by symbolic equality (via latex2sympy + grader),
        then pick the largest cluster. Falls back to string equality if the
        symbolic grader is unavailable.
        """
        extracted = [self.extract_final_answer(r) for r in raw_responses]

        if step_scores and len(step_scores) == len(raw_responses):
            best_raw = self.prm_min_max(raw_responses, step_scores)
            best_idx = raw_responses.index(best_raw)
            strategy = "PRM_MIN_MAX"
        else:
            # Phase 4b: lazy import + HybridVerifier dispatch
            try:
                from core.answer_verifiers import (
                    MathVerifier as _MV,
                    ProseVerifier as _PV,
                    HybridVerifier as _HV,
                )
            except Exception as _e:
                _MV = _PV = _HV = None
                print(f"[OpenR] answer_verifiers import failed: {_e}")

            if _HV is not None:
                _hv = _HV(_MV(self._math_equal_fn), _PV(), self.extract_final_answer)
                clusters = _hv.cluster(raw_responses)
                clusters.sort(key=lambda c: (-len(c["idx"]), c["idx"][0]))
                best_idx = clusters[0]["idx"][0]
                strategy = _hv.name_for(raw_responses)
            else:
                clusters = []
                for i, ans_i in enumerate(extracted):
                    placed = False
                    for c in clusters:
                        if self._math_equal(ans_i, c["rep"]):
                            c["idx"].append(i)
                            placed = True
                            break
                    if not placed:
                        clusters.append({"rep": ans_i, "idx": [i]})
                clusters.sort(key=lambda c: (-len(c["idx"]), c["idx"][0]))
                best_idx = clusters[0]["idx"][0]
                strategy = (
                    "SYMBOLIC_MAJORITY_VOTE"
                    if self._grader_available
                    else "MAJORITY_VOTE"
                )

        return {
            "best_response": raw_responses[best_idx],
            "final_answer": extracted[best_idx],
            "strategy_used": strategy,
            "all_candidates": raw_responses,
        }

