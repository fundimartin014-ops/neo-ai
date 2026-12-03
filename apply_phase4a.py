"""
apply_phase4a.py — warmup + inter-sample throttle.

A) Add _warmup_agent_core() to launcher.py and call it before the CLI loop.
B) Add 1.0s sleep between samples in orchestrator._generate().
"""

import ast
import pathlib
import shutil
import time

# ---------- Part A: warmup in launcher.py ----------
LH = pathlib.Path("launcher.py")
src = LH.read_text(encoding="utf-8")

if "_warmup_agent_core" in src:
    print("launcher.py: warmup already present")
else:
    anchor_def = "def main():\n"
    warmup_def = '''def _warmup_agent_core(agent_core):
    """One-time warmup so the first user query doesn't pay cold-start cost."""
    if not agent_core:
        return
    orch = agent_core.get("orchestrator")
    if not orch:
        return
    import time as _t
    print("[Warmup] Pre-warming reasoning pipeline...", flush=True)
    t0 = _t.time()
    # 1. Trigger _select_model directly (this is the 6-min slow path).
    try:
        if getattr(orch, "llm", None) and hasattr(orch.llm, "_select_model"):
            t_sel = _t.time()
            try:
                orch.llm._select_model("agent_orchestration")
                print(f"[Warmup] _select_model done in {_t.time()-t_sel:.1f}s", flush=True)
            except Exception as _e:
                print(f"[Warmup] _select_model non-fatal: {_e}", flush=True)
    except Exception as _e:
        print(f"[Warmup] outer: {_e}", flush=True)
    # 2. One real LLM call with num_samples=1 to warm everything else.
    try:
        import asyncio as _a
        try:
            _loop = _a.get_event_loop()
        except RuntimeError:
            _loop = _a.new_event_loop()
            _a.set_event_loop(_loop)
        _ = _loop.run_until_complete(
            orch._generate(
                prompt="Say OK.", system_prompt="reply with OK",
                task_type="general", num_samples=1,
            )
        )
    except Exception as _e:
        print(f"[Warmup] generate non-fatal: {_e}", flush=True)
    print(f"[Warmup] complete in {_t.time()-t0:.1f}s", flush=True)


'''
    if anchor_def not in src:
        print("ERROR: 'def main():' anchor missing")
        raise SystemExit(1)

    anchor_call = "    _OUTPUT_PREFIXES = (\n"
    if anchor_call not in src:
        print("ERROR: '_OUTPUT_PREFIXES = (' anchor missing")
        raise SystemExit(1)

    src = src.replace(anchor_def, warmup_def + anchor_def, 1)
    src = src.replace(
        anchor_call,
        "    _warmup_agent_core(agent_core)\n\n" + anchor_call,
        1,
    )

    backup = LH.with_suffix(LH.suffix + f".bak_phase4a_{int(time.time())}")
    shutil.copy2(LH, backup)
    try:
        ast.parse(src)
    except SyntaxError as e:
        print(f"launcher.py: patch would break syntax at line {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    LH.write_text(src, encoding="utf-8")
    print(f"launcher.py patched (backup: {backup.name})")

# ---------- Part B: inter-sample throttle in orchestrator.py ----------
OR = pathlib.Path("core/orchestrator.py")
src = OR.read_text(encoding="utf-8")

if "inter-sample throttle" in src:
    print("orchestrator.py: throttle already present")
else:
    old = (
        "            for i in range(num_samples):\n"
        "                try:\n"
        "                    result = await self.llm.generate(\n"
    )
    new = (
        "            for i in range(num_samples):\n"
        "                if i > 0:\n"
        "                    # inter-sample throttle: avoid Groq/OpenRouter 429s\n"
        "                    import asyncio as _a_sleep\n"
        "                    await _a_sleep.sleep(1.0)\n"
        "                try:\n"
        "                    result = await self.llm.generate(\n"
    )
    if old not in src:
        print("ERROR: sampling loop anchor missing")
        raise SystemExit(1)
    src = src.replace(old, new, 1)
    backup = OR.with_suffix(OR.suffix + f".bak_phase4a_{int(time.time())}")
    shutil.copy2(OR, backup)
    try:
        ast.parse(src)
    except SyntaxError as e:
        print(f"orchestrator.py: break at line {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    OR.write_text(src, encoding="utf-8")
    print(f"orchestrator.py patched (backup: {backup.name})")

print("done")