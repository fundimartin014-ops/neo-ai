"""
tools/relabel_prm_data.py — fix labels in an existing prm JSONL.

Applies 5 specific extraction fixes the v2 script misses:
  1. Strip leading \\$
  2. Drop \\text{...} content (not just unwrap)
  3. Strip trailing ^\\circ / ° / \\degree
  4. Strip trailing + C
  5. Split "expr = value" for derivative/integral notation

Also uses OpenR grader. Zero API calls — reads existing JSONL.
"""

import json
import re
import sys
from pathlib import Path

OPENR_AVAILABLE = False
_math_equal = None
try:
    _root = Path(__file__).resolve().parent.parent
    for _p in (_root / "vendor" / "openr", _root / "vendor" / "openr" / "latex2sympy"):
        if _p.exists() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from grader import math_equal as _math_equal  # type: ignore
    OPENR_AVAILABLE = True
except Exception as e:
    print(f"[info] OpenR grader unavailable ({e})")


def normalize(s):
    """v3 normalizer with all 5 fixes."""
    if s is None:
        return None
    s = str(s).strip()

    # 1. Strip leading \\$ and trailing $
    s = re.sub(r"^\\?\$+", "", s)
    s = re.sub(r"\$+$", "", s)

    # Strip \\displaystyle / \\textstyle
    s = re.sub(r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)\s*", "", s)

    # 2. Drop \\text{...} content entirely (with nesting depth handling via iterative)
    for _ in range(3):
        s = re.sub(
            r"\\(?:text|textrm|mathrm|mathbf|mathit|mbox|operatorname|textit)\{[^{}]*\}",
            "",
            s,
        )

    # 3. Strip trailing degree notations
    s = re.sub(r"(\^?\s*\\circ|\\degree|°)\s*$", "", s)

    # 4. Strip trailing "+ C" (constant of integration)
    s = re.sub(r"\s*\+\s*C\s*$", "", s, flags=re.IGNORECASE)

    # 5. Split derivative/integral notation: "\\frac{d}{dx}f(x) = result" -> "result"
    if "\\frac{d}{d" in s or "\\dfrac{d}{d" in s or "\\int" in s and "=" in s:
        parts = s.split("=", 1)
        if len(parts) == 2 and parts[1].strip():
            s = parts[1].strip()

    # Also handle "x = 5" -> "5"
    m = re.match(r"^\s*[a-zA-Z]\s*=\s*(.+)$", s)
    if m:
        s = m.group(1).strip()

    # Remove LaTeX spacing macros and whitespace
    s = re.sub(r"\\[,;! ]", "", s)
    s = re.sub(r"\s+", "", s)
    s = s.rstrip(".,;")
    return s


def answers_match(pred, gt):
    if pred is None or gt is None:
        return False
    p, g = normalize(pred), normalize(gt)
    if not p or not g:
        return False
    if p == g:
        return True
    try:
        return abs(float(p) - float(g)) < 1e-6
    except (ValueError, TypeError):
        pass
    if OPENR_AVAILABLE and _math_equal is not None:
        try:
            return bool(_math_equal(p, g))
        except Exception:
            pass
    return False


def main():
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "data/prm_batch1.jsonl")
    dst = src.with_name(src.stem + "_relabeled" + src.suffix)

    if not src.exists():
        print(f"ERROR: {src} not found")
        sys.exit(1)

    records = []
    with open(src, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    print(f"Read {len(records)} records from {src}")
    print(f"OpenR grader: {OPENR_AVAILABLE}")

    before_correct = sum(1 for r in records if r.get("correct"))
    before_pos = sum(r["labels"].count("+") for r in records)
    before_total = sum(len(r["labels"]) for r in records)

    fixed_count = 0
    for r in records:
        was_correct = r.get("correct")
        now_correct = answers_match(r.get("predicted"), r.get("ground_truth"))
        r["correct"] = now_correct
        r["labels"] = ["+" if now_correct else "-"] * len(r["steps"])
        if now_correct != was_correct:
            fixed_count += 1

    after_correct = sum(1 for r in records if r.get("correct"))
    after_pos = sum(r["labels"].count("+") for r in records)

    with open(dst, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    print()
    print("=== Relabel summary ===")
    print(f"Records: {len(records)}")
    print(f"Solutions flipped: {fixed_count}")
    print()
    print(f"                       BEFORE    AFTER")
    print(f"Correct solutions:     {before_correct:>4} ({100*before_correct/len(records):.1f}%)  "
          f"{after_correct:>4} ({100*after_correct/len(records):.1f}%)")
    print(f"Positive steps:        {before_pos:>4} ({100*before_pos/max(before_total,1):.1f}%)  "
          f"{after_pos:>4} ({100*after_pos/max(before_total,1):.1f}%)")
    print()
    print(f"Output: {dst}")
    print()
    if after_correct / len(records) >= 0.90:
        print("✓ Ready to train on this batch")
    else:
        print(f"⚠ Still under 90% correct — review the label flips below")
        print()
        # Show up to 10 examples of newly-correct solutions
        shown = 0
        for r in records:
            if r.get("correct") and r["labels"] and r["labels"][0] == "+":
                # Re-check if this was previously wrong by seeing if we flipped it
                if shown < 10 and r.get("predicted") and r.get("ground_truth"):
                    p, g = normalize(r["predicted"]), normalize(r["ground_truth"])
                    if p != g and p and g:
                        print(f"  fixed: {r['predicted'][:40]!r} → {p[:20]!r}  vs gt {g[:20]!r}")
                        shown += 1


if __name__ == "__main__":
    main()