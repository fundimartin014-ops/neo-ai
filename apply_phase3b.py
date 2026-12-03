"""
apply_phase3b.py

Fix: make _is_hard_query() defer to the shared is_reasoning_task() detector
so that all math/reasoning markers (integrate, differentiate, solve for,
integral, derivative, simplify, factor, prove, theorem, lemma, ...) trigger
multi-sample + symbolic verification, not just the local _HARD_MARKERS list.

Idempotent. Backs up first.
"""

import ast
import pathlib
import shutil
import time

TARGET = pathlib.Path("core/orchestrator.py")
if not TARGET.exists():
    print(f"ERROR: {TARGET} not found")
    raise SystemExit(1)

src = TARGET.read_text(encoding="utf-8")

if "_is_hard_query delegates to shared detector" in src:
    print("already patched, nothing to do")
    raise SystemExit(0)

old = (
    "    def _is_hard_query(self, prompt: str) -> bool:\n"
    "        p = (prompt or \"\").lower()\n"
    "        if any(m in p for m in self._HARD_MARKERS):\n"
    "            return True\n"
    "        # Long prompts / many question marks are usually multi-part\n"
    "        if len(p) > 1200 and p.count(\"?\") >= 2:\n"
    "            return True\n"
    "        return False\n"
)

new = (
    "    def _is_hard_query(self, prompt: str) -> bool:\n"
    "        # _is_hard_query delegates to shared detector (core.reasoning_task)\n"
    "        # so that any marker in _REASONING_MARKERS (integrate, differentiate,\n"
    "        # solve for, integral, derivative, prove, theorem, ...) escalates to\n"
    "        # multi-sample symbolic verification, not just the local _HARD_MARKERS.\n"
    "        try:\n"
    "            from core.reasoning_task import is_reasoning_task\n"
    "            if is_reasoning_task(prompt):\n"
    "                return True\n"
    "        except Exception:\n"
    "            pass\n"
    "        p = (prompt or \"\").lower()\n"
    "        if any(m in p for m in self._HARD_MARKERS):\n"
    "            return True\n"
    "        # Long prompts / many question marks are usually multi-part\n"
    "        if len(p) > 1200 and p.count(\"?\") >= 2:\n"
    "            return True\n"
    "        return False\n"
)

if old not in src:
    print("ERROR: anchor not found")
    print("Looking for 'def _is_hard_query' ...")
    for i, line in enumerate(src.split("\n"), 1):
        if "_is_hard_query" in line:
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)

backup = TARGET.with_suffix(TARGET.suffix + f".bak_phase3b_{int(time.time())}")
shutil.copy2(TARGET, backup)
print(f"backup: {backup}")

new_src = src.replace(old, new, 1)

# Syntax check before writing
try:
    ast.parse(new_src)
except SyntaxError as e:
    print(f"ERROR: patched source does not parse: {e}")
    print(f"  line {e.lineno}: {e.text!r}")
    print("file NOT modified (backup preserved)")
    raise SystemExit(1)

TARGET.write_text(new_src, encoding="utf-8")
print("patched core/orchestrator.py")
print("verify marker present:", "_is_hard_query delegates to shared detector" in new_src)
print("verify import present:", "from core.reasoning_task import is_reasoning_task" in new_src)