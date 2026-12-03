"""
apply_phase3.py

Phase 3: attach symbolic math grading (vendored OpenR latex2sympy + grader.py)
to core/openr_verifier.py so that MAJORITY_VOTE clusters by symbolic equality
instead of string equality.

Idempotent. Creates a timestamped backup before writing.
"""

import pathlib
import re
import shutil
import sys
import time

TARGET = pathlib.Path("core/openr_verifier.py")

if not TARGET.exists():
    print(f"ERROR: {TARGET} not found")
    raise SystemExit(1)

src = TARGET.read_text(encoding="utf-8")

if "_openr_math_equal" in src:
    print("already patched, nothing to do")
    raise SystemExit(0)

backup = TARGET.with_suffix(TARGET.suffix + f".bak_phase3_{int(time.time())}")
shutil.copy2(TARGET, backup)
print(f"backup: {backup}")


def insert_into_init(text: str) -> str:
    """
    Find the OpenRVerifier class __init__ and insert the grader-import block
    as the first statements. We use a simple marker: find 'def __init__(self):'
    inside 'class OpenRVerifier', and insert right after it, matching the
    indentation of the body that follows.
    """
    cls_match = re.search(r"^class OpenRVerifier\b", text, re.MULTILINE)
    if not cls_match:
        raise SystemExit("ERROR: 'class OpenRVerifier' not found")

    init_match = re.search(
        r"^([ \t]+)def __init__\(self[^)]*\)[ \t]*:\s*\n",
        text[cls_match.end():],
        re.MULTILINE,
    )
    if not init_match:
        raise SystemExit("ERROR: __init__ not found in OpenRVerifier")

    init_start_abs = cls_match.end() + init_match.end()
    indent = init_match.group(1)
    body_indent = indent + "    "

    insertion = (
        f"{body_indent}# --- Phase 3: symbolic math grading (vendored OpenR grader) ---\n"
        f"{body_indent}import sys as _sys\n"
        f"{body_indent}from pathlib import Path as _Path\n"
        f"{body_indent}\n"
        f"{body_indent}_project_root = _Path(__file__).resolve().parent.parent\n"
        f"{body_indent}_grader_dir = _project_root / \"vendor\" / \"openr\"\n"
        f"{body_indent}_l2s_dir = _project_root / \"vendor\" / \"openr\" / \"latex2sympy\"\n"
        f"{body_indent}\n"
        f"{body_indent}for _d in (_grader_dir, _l2s_dir):\n"
        f"{body_indent}    if _d.exists() and str(_d) not in _sys.path:\n"
        f"{body_indent}        _sys.path.insert(0, str(_d))\n"
        f"{body_indent}\n"
        f"{body_indent}try:\n"
        f"{body_indent}    from grader import math_equal as _openr_math_equal\n"
        f"{body_indent}    self._math_equal_fn = _openr_math_equal\n"
        f"{body_indent}    self._grader_available = True\n"
        f"{body_indent}    print(\"[OpenR] symbolic math grader attached (latex2sympy + grader.py)\")\n"
        f"{body_indent}except Exception as _e:\n"
        f"{body_indent}    self._math_equal_fn = None\n"
        f"{body_indent}    self._grader_available = False\n"
        f"{body_indent}    print(f\"[OpenR] symbolic grader unavailable ({{_e.__class__.__name__}}: {{_e}}); falling back to string vote\")\n"
        f"{body_indent}\n"
    )

    return text[:init_start_abs] + insertion + text[init_start_abs:]


def add_math_equal_method(text: str) -> str:
    """
    Insert a `_math_equal` method right before `def evaluate_candidates`.
    """
    marker = re.search(
        r"^([ \t]+)def evaluate_candidates\(",
        text,
        re.MULTILINE,
    )
    if not marker:
        raise SystemExit("ERROR: evaluate_candidates not found")

    indent = marker.group(1)

    method = (
        f"{indent}def _math_equal(self, a: str, b: str) -> bool:\n"
        f"{indent}    \"\"\"Symbolic equality via vendored OpenR grader; falls back to string.\"\"\"\n"
        f"{indent}    if self._math_equal_fn is None:\n"
        f"{indent}        return (a or \"\").strip() == (b or \"\").strip()\n"
        f"{indent}    import concurrent.futures as _cf\n"
        f"{indent}    try:\n"
        f"{indent}        with _cf.ThreadPoolExecutor(max_workers=1) as pool:\n"
        f"{indent}            return bool(pool.submit(\n"
        f"{indent}                self._math_equal_fn, a, b, False, True, False\n"
        f"{indent}            ).result(timeout=5.0))\n"
        f"{indent}    except _cf.TimeoutError:\n"
        f"{indent}        print(f\"[OpenR] math_equal timeout on {{a[:20]!r}} vs {{b[:20]!r}}; using string compare\")\n"
        f"{indent}        return (a or \"\").strip() == (b or \"\").strip()\n"
        f"{indent}    except Exception:\n"
        f"{indent}        return (a or \"\").strip() == (b or \"\").strip()\n"
        f"\n"
    )

    return text[:marker.start()] + method + text[marker.start():]


def replace_evaluate_candidates(text: str) -> str:
    """
    Replace the entire evaluate_candidates method body with the symbolic-cluster
    version. We match from 'def evaluate_candidates' to the next top-level def
    or class (whichever is first), keeping everything else.
    """
    pattern = re.compile(
        r"(?ms)^([ \t]+)def evaluate_candidates\([^)]*\)[^:]*:\n"
        r".*?"
        r"(?=^\1def |^\1class |^\S|\Z)"
    )
    match = pattern.search(text)
    if not match:
        raise SystemExit("ERROR: could not isolate evaluate_candidates body")

    indent = match.group(1)

    new_method = (
        f"{indent}def evaluate_candidates(self, raw_responses, step_scores=None):\n"
        f"{indent}    \"\"\"\n"
        f"{indent}    Cluster candidates by symbolic equality (via latex2sympy + grader),\n"
        f"{indent}    then pick the largest cluster. Falls back to string equality if the\n"
        f"{indent}    symbolic grader is unavailable.\n"
        f"{indent}    \"\"\"\n"
        f"{indent}    extracted = [self.extract_final_answer(r) for r in raw_responses]\n"
        f"\n"
        f"{indent}    if step_scores and len(step_scores) == len(raw_responses):\n"
        f"{indent}        best_raw = self.prm_min_max(raw_responses, step_scores)\n"
        f"{indent}        best_idx = raw_responses.index(best_raw)\n"
        f"{indent}        strategy = \"PRM_MIN_MAX\"\n"
        f"{indent}    else:\n"
        f"{indent}        clusters = []\n"
        f"{indent}        for i, ans_i in enumerate(extracted):\n"
        f"{indent}            placed = False\n"
        f"{indent}            for c in clusters:\n"
        f"{indent}                if self._math_equal(ans_i, c[\"rep\"]):\n"
        f"{indent}                    c[\"idx\"].append(i)\n"
        f"{indent}                    placed = True\n"
        f"{indent}                    break\n"
        f"{indent}            if not placed:\n"
        f"{indent}                clusters.append({{\"rep\": ans_i, \"idx\": [i]}})\n"
        f"{indent}        clusters.sort(key=lambda c: (-len(c[\"idx\"]), c[\"idx\"][0]))\n"
        f"{indent}        best_idx = clusters[0][\"idx\"][0]\n"
        f"{indent}        strategy = (\n"
        f"{indent}            \"SYMBOLIC_MAJORITY_VOTE\"\n"
        f"{indent}            if self._grader_available\n"
        f"{indent}            else \"MAJORITY_VOTE\"\n"
        f"{indent}        )\n"
        f"\n"
        f"{indent}    return {{\n"
        f"{indent}        \"best_response\": raw_responses[best_idx],\n"
        f"{indent}        \"final_answer\": extracted[best_idx],\n"
        f"{indent}        \"strategy_used\": strategy,\n"
        f"{indent}        \"all_candidates\": raw_responses,\n"
        f"{indent}    }}\n"
        f"\n"
    )

    return text[:match.start()] + new_method + text[match.end():]


# Apply the three edits in order
src = insert_into_init(src)
src = add_math_equal_method(src)
src = replace_evaluate_candidates(src)

# Syntax check
import ast
try:
    ast.parse(src)
except SyntaxError as e:
    print(f"ERROR: patched file does not parse: {e}")
    print(f"  line {e.lineno}: {e.text!r}")
    print("backup preserved at:", backup)
    raise SystemExit(1)

TARGET.write_text(src, encoding="utf-8")
print("patched core/openr_verifier.py")
print("verify: '_openr_math_equal' present:", "_openr_math_equal" in src)
print("verify: 'SYMBOLIC_MAJORITY_VOTE' present:", "SYMBOLIC_MAJORITY_VOTE" in src)