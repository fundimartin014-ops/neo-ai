import pathlib
import re

p = pathlib.Path("core/orchestrator.py")
src = p.read_text(encoding="utf-8")

if "from core.reasoning_task import is_reasoning_task" in src:
    print("orchestrator.py already patched")
    raise SystemExit(0)

# Replace the inline _NEOTOOL_RIDDLE_MARKERS tuple and _is_reasoning_task
# computation with a call to the shared function.
old_block_re = re.compile(
    r"( *)if self\.neo_tools and not _is_reasoning_task:"  # marker
)
# We'll do a two-part replacement:
# 1. Replace the tuple block:
old_tuple_re = re.compile(
    r"( *)# \[NeoTool-veto\] riddle queries must reach the ReAct loop\n"
    r"\1_RIDDLE_M = \([^)]*\)\n"
    r"\1_is_reason = any\(m in \(user_input or \"\"\)\.lower\(\) for m in _RIDDLE_M\)\n",
    re.S,
)

# If the earlier patch used different variable names (say _NEOTOOL_RIDDLE_MARKERS),
# try a second pattern.
old_tuple_re_alt = re.compile(
    r"( *)_NEOTOOL_RIDDLE_MARKERS = \([^)]*\)\n"
    r"\1_q = \(user_input or \"\"\)\.lower\(\)\n"
    r"\1_is_reasoning_task = any\(m in _q for m in _NEOTOOL_RIDDLE_MARKERS\)\n",
    re.S,
)

new_block = (
    "        # [NeoTool-veto] shared detector — see core/reasoning_task.py\n"
    "        try:\n"
    "            from core.reasoning_task import is_reasoning_task\n"
    "        except ImportError:\n"
    "            def is_reasoning_task(_t):\n"
    "                return False\n"
    "        _is_reasoning_task = is_reasoning_task(user_input)\n"
    "        if _is_reasoning_task:\n"
    "            print(f\"[Orchestrator] Riddle task; NeoToolPlugin vetoed: {user_input[:60]!r}\")\n"
)

new_src, n1 = old_tuple_re.subn(new_block, src, count=1)
if n1 == 0:
    new_src, n2 = old_tuple_re_alt.subn(new_block, src, count=1)
    n = n2
else:
    n = n1

if n == 0:
    print("ERROR: could not find the NeoTool veto block.")
    for i, line in enumerate(src.split("\n"), 1):
        if "_RIDDLE_M" in line or "is_reason" in line or "NeoTool-veto" in line:
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)

backup = p.with_suffix(p.suffix + ".bak_v5")
backup.write_text(src, encoding="utf-8")
print(f"backup written: {backup}")

p.write_text(new_src, encoding="utf-8")
print("patched orchestrator.py")

after = p.read_text(encoding="utf-8")
assert "from core.reasoning_task import is_reasoning_task" in after, "import missing"
print("verify: shared import present")