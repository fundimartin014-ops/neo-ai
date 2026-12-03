"""
apply_phase5b_v2.py — replace dead model IDs where they actually live.

Targets:
  core/llm_router.py         - fallback chain slot definitions
  neo_models_catalog.py      - catalog that _select_model reads
  known_good_models.json     - possible whitelist

Ignores:
  *.bak files (historical)
  neo_patch_v*.py (stale patch scripts)
  .venv/ (unrelated)
  free-llm-gateway/ (separate project)
"""

import ast
import json
import pathlib
import shutil
import time

REPLACEMENTS = [
    ("nvidia/nemotron-3-super-120b-a12b:free",
     "nvidia/nemotron-3-ultra-550b-a55b:free"),
    ("qwen/qwen3.8-27b:free",
     "qwen/qwen3-next-80b-a3b-instruct:free"),
]

TARGETS = [
    pathlib.Path("core/llm_router.py"),
    pathlib.Path("neo_models_catalog.py"),
    pathlib.Path("known_good_models.json"),
]

ts = int(time.time())
total_changes = 0
patched_files = []

for target in TARGETS:
    if not target.exists():
        print(f"SKIP  {target}  (not found)")
        continue

    src = target.read_text(encoding="utf-8")
    file_changes = []

    for old, new in REPLACEMENTS:
        count = src.count(old)
        if count > 0:
            src = src.replace(old, new)
            file_changes.append(f"  {old}\n  -> {new}  ({count}x)")

    if not file_changes:
        print(f"CLEAN {target}  (no dead IDs)")
        continue

    # Syntax check
    try:
        if target.suffix == ".py":
            ast.parse(src)
        elif target.suffix == ".json":
            json.loads(src)
    except (SyntaxError, json.JSONDecodeError) as e:
        print(f"ERROR {target}: {e}")
        continue

    backup = target.parent / (target.name + f".bak_5b2_{ts}")
    shutil.copy2(target, backup)
    target.write_text(src, encoding="utf-8")

    print(f"PATCHED {target}  (backup: {backup.name})")
    for c in file_changes:
        print(c)
    total_changes += len(file_changes)
    patched_files.append(target)

print()
if total_changes == 0:
    print("No dead IDs found in runtime files. Already clean?")
else:
    print(f"=== {total_changes} replacements across {len(patched_files)} files ===")
    print()
    print("Verify the change took:")
    print('  Select-String -Path "C:\\Neo AI\\core\\llm_router.py" -Pattern "nemotron-3-super|qwen3.8-27b"')
    print("  (expect: no output)")
    print()
    print("Restart Neo. Expected: warmup ~25-40s instead of ~80s.")