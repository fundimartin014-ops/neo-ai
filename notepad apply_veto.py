import pathlib

p = pathlib.Path("core/orchestrator.py")
src = p.read_text(encoding="utf-8")

if "[NeoTool-veto]" in src:
    print("already patched, nothing to do")
    raise SystemExit(0)

old = (
    "    async def run(self, user_input: str, conversation_history: List[Dict] = None) -> str:\n"
    "        if self.neo_tools:\n"
)

new = (
    "    async def run(self, user_input: str, conversation_history: List[Dict] = None) -> str:\n"
    "        # [NeoTool-veto] riddle queries must reach the ReAct loop\n"
    "        _RIDDLE_M = (\n"
    '            "riddle", "how many", "how much", "all but",\n'
    '            "left alive", "if a farmer", "if a man", "if a shepherd",\n'
    "        )\n"
    '        _is_reason = any(m in (user_input or "").lower() for m in _RIDDLE_M)\n'
    "        if _is_reason:\n"
    '            print(f"[Orchestrator] Riddle task; NeoToolPlugin vetoed: {user_input[:60]!r}")\n'
    "        if self.neo_tools and not _is_reason:\n"
)

if old not in src:
    print("ERROR: anchor not found")
    for line in src.split("\n"):
        if "async def run" in line:
            print("Actual signature:", repr(line))
            break
    raise SystemExit(1)

backup = p.with_suffix(p.suffix + ".bak_veto2")
backup.write_text(src, encoding="utf-8")
print(f"backup written: {backup}")

p.write_text(src.replace(old, new, 1), encoding="utf-8")
print("patched OK")

after = p.read_text(encoding="utf-8")
assert "[NeoTool-veto]" in after, "veto marker missing after write"
assert "Riddle task; NeoToolPlugin vetoed" in after, "print line missing after write"
print("verify: both markers present")