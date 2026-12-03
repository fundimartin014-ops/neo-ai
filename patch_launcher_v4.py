import pathlib
import re

p = pathlib.Path("launcher.py")
src = p.read_text(encoding="utf-8")

if "from core.reasoning_task import is_reasoning_task" in src:
    print("launcher.py already patched")
    raise SystemExit(0)

# The current block in launcher.py that we need to replace is the inline
# _RIDDLE_MARKERS tuple and the _is_reasoning_task computation. Match it
# by its marker comment to avoid relying on exact indentation.
old_block_re = re.compile(
    r"( *)# \[OpenR-veto\] Skip skill pre-flight for riddle/logic queries so\n"
    r"\1# they reach NeoOrchestrator\.run\(\) and get self-consistency\.\n"
    r"\1_RIDDLE_MARKERS = \([^)]*\)\n"
    r"\1_q_low = query\.lower\(\)\n"
    r"\1_is_reasoning_task = any\(m in _q_low for m in _RIDDLE_MARKERS\)\n",
    re.S,
)

new_block = (
    "import sys as _sys\n"
    "\n"
    "if PROJECT_ROOT not in _sys.path:\n"
    "    _sys.path.insert(0, str(PROJECT_ROOT))\n"
    "\n"
    "try:\n"
    "    from core.reasoning_task import is_reasoning_task\n"
    "except ImportError:\n"
    "    def is_reasoning_task(text):\n"
    "        return False\n"
    "\n"
    "_is_reasoning_task = is_reasoning_task(query)\n"
    "if _is_reasoning_task:\n"
    "    print(f\"[Neo] Riddle detected; routing to orchestrator (skills vetoed): {query!r}\")\n"
)

new_src, n = old_block_re.subn(new_block, src, count=1)

if n == 0:
    print("ERROR: could not find the _RIDDLE_MARKERS block in launcher.py.")
    print("Looking for the marker comment '# [OpenR-veto] Skip skill pre-flight'")
    for i, line in enumerate(src.split("\n"), 1):
        if "OpenR-veto" in line or "_RIDDLE_MARKERS" in line or "_is_reasoning_task" in line:
            print(f"  line {i}: {line!r}")
    raise SystemExit(1)

backup = p.with_suffix(p.suffix + ".bak_v4")
backup.write_text(src, encoding="utf-8")
print(f"backup written: {backup}")

p.write_text(new_src, encoding="utf-8")
print("patched launcher.py")

# Verify
after = p.read_text(encoding="utf-8")
assert "from core.reasoning_task import is_reasoning_task" in after, "import missing"
assert "OpenR-veto" not in after, "old marker comment still present"
print("verify: import present, old marker gone")