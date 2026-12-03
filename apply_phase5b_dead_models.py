"""
apply_phase5b_dead_models.py — replace 2 dead OpenRouter model IDs.

  nvidia/nemotron-3-super-120b-a12b:free -> nvidia/nemotron-3-ultra-550b-a55b:free
  qwen/qwen3.8-27b:free -> qwen/qwen3-next-80b-a3b-instruct:free

Both replacements are confirmed live in the current model catalog
(visible in the boot log). Kills ~18s of waste per fallback pass.

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5b_dead_models.py
"""

import ast
import pathlib
import shutil
import time

TARGET = pathlib.Path.cwd() / "core" / "local_llm.py"
if not TARGET.exists():
    print(f"ERROR: {TARGET} not found")
    raise SystemExit(1)

src = TARGET.read_text(encoding="utf-8")
ts = int(time.time())

replacements = [
    ("nvidia/nemotron-3-super-120b-a12b:free",
     "nvidia/nemotron-3-ultra-550b-a55b:free"),
    ("qwen/qwen3.8-27b:free",
     "qwen/qwen3-next-80b-a3b-instruct:free"),
]

changed = []
for old, new in replacements:
    count = src.count(old)
    if count > 0:
        src = src.replace(old, new)
        changed.append(f"{old}  ->  {new}  ({count} occurrence{'s' if count>1 else ''})")
    else:
        # already patched, or not present
        if new in src:
            changed.append(f"{old}  already replaced")
        else:
            changed.append(f"WARNING: '{old}' not found")

try:
    ast.parse(src)
except SyntaxError as e:
    print(f"ERROR: line {e.lineno}: {e.text!r}")
    raise SystemExit(1)

backup = TARGET.parent / (TARGET.name + f".bak_phase5b_{ts}")
shutil.copy2(TARGET, backup)
TARGET.write_text(src, encoding="utf-8")

print("=== Phase 5b: dead model IDs patched ===")
for c in changed:
    print(f"  {c}")
print(f"Backup: {backup.name}")
print()
print("Restart Neo, expect [Warmup] complete in ~25-40s instead of ~99s")