"""
tools/gen_prm_data.py — v5.

Full-featured PRM training data generator for Groq.

Features:
  - Extracts final answers via \\boxed{}, "The answer is X", or **X** fallback
  - Uses OpenR's grader.math_equal for symbolic answer comparison
  - --model, --temperature, --reasoning-effort, --n-solutions, --sleep flags
  - --list-models to enumerate what Groq actually accepts on your key
  - --dry-run for one-shot connectivity check
  - Prints every HTTP error (no silent EMPTY)
  - Graceful Ctrl+C (flushes current batch, no traceback)

Known-good configuration (as of 2026-11-16 on free Groq tier):
  Model:       allam-2-7b
  Temperature: 1.4
  Expected:    45-65% correct → 40-60% positive steps

Usage:
  python tools/gen_prm_data.py --list-models
  python tools/gen_prm_data.py --dry-run
  python tools/gen_prm_data.py --model allam-2-7b --temperature 1.4 --n-solutions 10 --seed-file data/math_seed.jsonl --out data/prm_batch2.jsonl
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests


GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_URL = f"{GROQ_BASE}/chat/completions"
GROQ_MODELS_URL = f"{GROQ_BASE}/models"

# Defaults chosen from tested results on free Groq tier
GROQ_MODEL = "allam-2-7b"
GROQ_TEMPERATURE = 1.4
REASONING_EFFORT = None   # None | "low" | "medium" | "high"
SLEEP_BETWEEN_CALLS = 2.5

STEP_SPLIT_RE = re.compile(r"\n\n+|\nStep \d+:")

# Optional OpenR grader
OPENR_AVAILABLE = False
_openr_math_equal = None
try:
    _root = Path(__file__).resolve().parent.parent
    for _p in (_root / "vendor" / "openr", _root / "vendor" / "openr" / "latex2sympy"):
        if _p.exists() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from grader import math_equal as _openr_math_equal  # type: ignore
    OPENR_AVAILABLE = True
except Exception as _e:
    print(f"[info] OpenR grader not available ({type(_e).__name__}: {_e})")


def list_models(api_key):
    try:
        r = requests.get(GROQ_MODELS_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
        if r.status_code != 200:
            print(f"HTTP {r.status_code}: {r.text[:200]}")
            return
        data = r.json()
        ids = sorted(m["id"] for m in data.get("data", []))
        print(f"{len(ids)} live models on this account:")
        for mid in ids:
            print(f"  {mid}")
    except Exception as e:
        print(f"[error] {type(e).__name__}: {e}")


def call_groq(api_key, prompt, max_tokens=2048, temperature=None, retries=2):
    """Single Groq call. Returns text or None. Prints HTTP errors."""
    if temperature is None:
        temperature = GROQ_TEMPERATURE

    body = {
        "model": GROQ_MODEL,
        "messages": [
            {"role": "system", "content": "You are a math tutor. Reason step by step and put the final answer in \\boxed{}."},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if REASONING_EFFORT:
        body["reasoning_effort"] = REASONING_EFFORT

    for attempt in range(retries + 1):
        try:
            r = requests.post(
                GROQ_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=body,
                timeout=90,
            )
            if r.status_code == 200:
                msg = r.json()["choices"][0]["message"]
                content = (msg.get("content") or "").strip()
                if not content:
                    content = (msg.get("reasoning") or "").strip()
                if not content:
                    finish = r.json()["choices"][0].get("finish_reason", "?")
                    print(f"    [warn] 200 but empty content (finish_reason={finish})")
                return content if content else None
            if r.status_code == 429:
                print(f"    [warn] 429 rate-limited, waiting 15s")
                time.sleep(15)
                continue
            print(f"    [error] HTTP {r.status_code}: {r.text[:200]}")
            return None
        except Exception as e:
            print(f"    [warn] {type(e).__name__}: {e}")
            time.sleep(3)
    return None


def extract_boxed(text):
    """
    Extract final answer with multi-fallback:
      1. \\boxed{...} with balanced brace matching
      2. "The answer is X" / "Final answer: X" / "Answer = X"
      3. **X** markdown bold at end of text
      4. Last standalone number in text (last resort)
    """
    if not text:
        return None

    # 1. Balanced \boxed{...}
    marker = r"\boxed{"
    idx = text.rfind(marker)
    if idx >= 0:
        start = idx + len(marker)
        depth = 1
        i = start
        while i < len(text) and depth > 0:
            c = text[i]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            i += 1
        if depth == 0:
            result = text[start : i - 1].strip().rstrip(".,;")
            if result:
                return result

    # 2. "The answer is X" / "Final answer: X"
    m = re.search(
        r"(?:final\s+)?answer(?:\s+is|\s*[:=])\s*\$?([^\n\.\;]{1,80})",
        text,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1).strip().rstrip(".,;")
        if candidate and len(candidate) < 80:
            return candidate

    # 3. **X** markdown bold at end
    m = re.search(r"\*\*([^*\n]{1,60})\*\*\s*$", text)
    if m:
        return m.group(1).strip()

    # 4. Last standalone number (only if reasonable)
    nums = re.findall(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?![\w.])", text)
    if nums:
        return nums[-1]

    return None


def normalize_answer(s):
    """Strip LaTeX wrappers and formatting that confuse comparison."""
    if s is None:
        return None
    s = str(s).strip()
    # Strip leading \\$ and trailing $
    s = re.sub(r"^\\?\$+", "", s)
    s = re.sub(r"\$+$", "", s)
    # Strip \displaystyle etc
    s = re.sub(r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)\s*", "", s)
    # Strip \text{...} (3 passes for nesting)
    for _ in range(3):
        s = re.sub(
            r"\\(?:text|textrm|mathrm|mathbf|mathit|mbox|operatorname|textit)\{[^{}]*\}",
            "",
            s,
        )
    # Strip trailing degree notations
    s = re.sub(r"(\^?\s*\\circ|\\degree|°)\s*$", "", s)
    # Strip trailing "+ C" (integration constant)
    s = re.sub(r"\s*\+\s*C\s*$", "", s, flags=re.IGNORECASE)
    # Handle derivative/integral notation: "d/dx f = result" -> "result"
    if "\\frac{d}{d" in s or "\\dfrac{d}{d" in s or ("\\int" in s and "=" in s):
        parts = s.split("=", 1)
        if len(parts) == 2 and parts[1].strip():
            s = parts[1].strip()
    # Handle "x = 5" -> "5"
    m = re.match(r"^\s*[a-zA-Z]\s*=\s*(.+)$", s)
    if m:
        s = m.group(1).strip()
    # Remove LaTeX spacing macros and whitespace
    s = re.sub(r"\\[,;! ]", "", s)
    s = re.sub(r"\s+", "", s)
    s = s.rstrip(".,;")
    return s


def answers_match(pred, gt):
    """Compare via string → numeric → OpenR grader."""
    if pred is None or gt is None:
        return False
    p, g = normalize_answer(pred), normalize_answer(gt)
    if not p or not g:
        return False
    if p == g:
        return True
    try:
        return abs(float(p) - float(g)) < 1e-6
    except (ValueError, TypeError):
        pass
    if OPENR_AVAILABLE and _openr_math_equal is not None:
        try:
            return bool(_openr_math_equal(p, g))
        except Exception:
            pass
    return False


def split_steps(text):
    """Split a solution into reasoning steps."""
    if not text:
        return []
    parts = STEP_SPLIT_RE.split(text)
    return [p.strip() for p in parts if p.strip() and len(p.strip()) > 20]


def load_seed(seed_file):
    p = Path(seed_file)
    if p.exists():
        problems = []
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    problems.append(json.loads(line))
        print(f"Loaded {len(problems)} problems from {seed_file}")
        return problems
    print(f"[warn] {seed_file} not found")
    sys.exit(1)


def main():
    global GROQ_MODEL, GROQ_TEMPERATURE, REASONING_EFFORT

    parser = argparse.ArgumentParser()
    parser.add_argument("--seed-file", default="data/math_seed.jsonl")
    parser.add_argument("--n-solutions", type=int, default=10)
    parser.add_argument("--out", default=None)
    parser.add_argument("--max-problems", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=SLEEP_BETWEEN_CALLS)
    parser.add_argument("--model", default=None, help="Groq model ID")
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument(
        "--reasoning-effort",
        default=None,
        choices=["low", "medium", "high"],
        help="For reasoning models only. Groq rejects 'none'.",
    )
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.model:
        GROQ_MODEL = args.model
    if args.temperature is not None:
        GROQ_TEMPERATURE = args.temperature
    if args.reasoning_effort:
        REASONING_EFFORT = args.reasoning_effort

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        print("ERROR: GROQ_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    if args.list_models:
        list_models(api_key)
        sys.exit(0)

    if args.dry_run:
        print(f"[dry-run] model={GROQ_MODEL}  temperature={GROQ_TEMPERATURE}  reasoning_effort={REASONING_EFFORT}")
        test = call_groq(api_key, r"What is 2+2? Answer with \boxed{}.")
        if test:
            print(f"[dry-run] OK — {test[:100]!r}")
            sys.exit(0)
        print("[dry-run] FAILED — see error above")
        sys.exit(1)

    problems = load_seed(args.seed_file)
    if args.max_problems:
        problems = problems[: args.max_problems]

    out_path = Path(args.out or f"data/prm_batch_{datetime.now():%Y%m%d_%H%M%S}.jsonl")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    est_min = len(problems) * args.n_solutions * args.sleep / 60
    print(f"Model: {GROQ_MODEL}")
    print(f"Temperature: {GROQ_TEMPERATURE}")
    print(f"Reasoning effort: {REASONING_EFFORT or '(default)'}")
    print(f"Problems: {len(problems)} × {args.n_solutions} solutions = {len(problems) * args.n_solutions} calls")
    print(f"Estimated: ~{est_min:.1f} min")
    print(f"OpenR grader: {OPENR_AVAILABLE}")
    print(f"Output: {out_path}")
    print()

    total_steps = 0
    total_pos = 0
    total_correct = 0
    total_generated = 0
    total_empty = 0

    f = open(out_path, "w", encoding="utf-8")
    try:
        for i, prob in enumerate(problems, 1):
            question = prob.get("problem") or prob.get("question") or ""
            gt = prob.get("answer") or prob.get("final_answer") or ""
            if not question or not gt:
                print(f"[skip] {i}: missing data")
                continue

            print(f"[{i}/{len(problems)}] {question[:65]}...")

            for j in range(args.n_solutions):
                response = call_groq(api_key, question, temperature=GROQ_TEMPERATURE)
                time.sleep(args.sleep)

                if not response:
                    print(f"  sol {j+1}: EMPTY")
                    total_empty += 1
                    continue

                pred = extract_boxed(response)
                is_correct = answers_match(pred, str(gt))

                steps = split_steps(response)
                if len(steps) < 2:
                    print(f"  sol {j+1}: {len(steps)} steps, skip")
                    continue

                labels = ["+" if is_correct else "-"] * len(steps)
                record = {
                    "problem": question,
                    "steps": steps,
                    "labels": labels,
                    "predicted": pred,
                    "ground_truth": gt,
                    "correct": is_correct,
                }
                f.write(json.dumps(record) + "\n")
                f.flush()

                total_steps += len(steps)
                total_pos += sum(1 for x in labels if x == "+")
                total_correct += 1 if is_correct else 0
                total_generated += 1
                status = "✓" if is_correct else "✗"
                print(f"  sol {j+1}: {status} {len(steps)} steps  pred={pred!r}")
    except KeyboardInterrupt:
        print("\n[interrupted by user — flushing partial data]")
    finally:
        f.close()

    print()
    print("=== Complete ===")
    print(f"Model: {GROQ_MODEL} @ T={GROQ_TEMPERATURE}")
    print(f"Generated: {total_generated}  Empty: {total_empty}")
    print(f"Correct: {total_correct} ({100*total_correct/max(total_generated,1):.1f}%)")
    print(f"Total steps: {total_steps}")
    print(f"Positive steps: {total_pos} ({100*total_pos/max(total_steps,1):.1f}%)")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[interrupted]")
        sys.exit(130)