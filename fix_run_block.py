import pathlib

p = pathlib.Path("core/orchestrator.py")
src = p.read_text(encoding="utf-8")

# The three broken references to fix:
# 1. Remove the duplicate "if _is_reason:" block (2 lines)
# 2. Rename "not _is_reason:" to "not _is_reasoning_task:"

# Step 1: remove the broken duplicate block
broken_block = (
    '        if _is_reason:\n'
    '            print(f"[Orchestrator] Riddle task; NeoToolPlugin vetoed: {user_input[:60]!r}")\n'
)

if broken_block in src:
    src = src.replace(broken_block, "", 1)
    print("removed broken 'if _is_reason:' block")
else:
    print("WARNING: broken 'if _is_reason:' block not found (may already be removed)")

# Step 2: fix the guard reference
old_guard = "if self.neo_tools and not _is_reason:"
new_guard = "if self.neo_tools and not _is_reasoning_task:"

if old_guard in src:
    count = src.count(old_guard)
    src = src.replace(old_guard, new_guard)
    print(f"renamed guard: {count} match(es) fixed")
else:
    print("WARNING: 'not _is_reason:' guard not found (may already be fixed)")

# Step 3: sanity — no bare _is_reason left
import re
if re.search(r"_is_reason(?!ing_task)\b", src):
    print("ERROR: stray _is_reason reference remains — aborting")
    for i, line in enumerate(src.split("\n"), 1):
        if re.search(r"_is_reason(?!ing_task)\b", line):
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)

# Write it back
p.write_text(src, encoding="utf-8")
print("wrote core/orchestrator.py")

# Verify
import ast
ast.parse(p.read_text(encoding="utf-8"))
print("parses OK")

# Show the top of run() for eyeball check
lines = p.read_text(encoding="utf-8").split("\n")
for i, line in enumerate(lines, 1):
    if "async def run(self, user_input" in line:
        for j in range(i - 1, min(i + 14, len(lines))):
            print(f"{j+1:4}: {lines[j]}")
        break