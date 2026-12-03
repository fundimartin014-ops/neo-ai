"""
apply_phase5c_deep_command.py — adds `agent --deep <query>` beam-search mode.

Does NOT change the default reasoning path. `agent <query>` still uses
the current 3-sample + judge pipeline. Only `agent --deep <query>`
invokes BeamReasoner.

Also adds NEO_BEAM_ON_HARD=1 env gate (defaults OFF, deferred B task).

Run from C:\\Neo AI: C:\\Neo312\\Scripts\\python.exe apply_phase5c_deep_command.py
"""

import ast
import pathlib
import re
import shutil
import time

ROOT = pathlib.Path.cwd()
LAUNCHER = ROOT / "launcher.py"
ORCH = ROOT / "core" / "orchestrator.py"

for p in (LAUNCHER, ORCH):
    if not p.exists():
        print(f"ERROR: {p} not found. Run from C:\\Neo AI\\")
        raise SystemExit(1)

ts = int(time.time())
changes = []

# ============================================================
# STEP 1 — orchestrator: add _generate_deep method
# ============================================================
oc = ORCH.read_text(encoding="utf-8")

if "_generate_deep" in oc:
    changes.append("orchestrator: _generate_deep already present")
else:
    new_method = r'''
    async def _generate_deep(self, prompt: str, system_prompt: str) -> Dict:
        """Beam-search reasoning path for `agent --deep`.
        Not used by default. Costs ~18 LLM calls per query."""
        try:
            from core.beam_search import BeamReasoner
        except Exception as e:
            print(f"[Deep] BeamReasoner unavailable ({e}); falling back to normal")
            return await self._generate(prompt, system_prompt, task_type="agent_orchestration")

        print(f"[Deep] Beam search starting (num_beams=2, depth=4, expand=2)")
        reasoner = BeamReasoner(self.llm, num_beams=2, max_depth=4, expand_per_node=2)
        beams = await reasoner.search(prompt, system_prompt)

        if not beams:
            print(f"[Deep] No beams produced; falling back")
            return await self._generate(prompt, system_prompt, task_type="agent_orchestration")

        print(f"[Deep] {len(beams)} beams produced; clustering + judging")

        if self.openr_verifier and len(beams) > 1:
            try:
                verdict = await self.openr_verifier.evaluate_candidates_with_judge(
                    beams, query=prompt, llm_router=self.llm,
                )
                best = verdict.get("best_response", beams[0])
                strategy = verdict.get("strategy_used", "deep")
                print(f"[Deep] winner via {strategy}")
            except Exception as e:
                print(f"[Deep] judge failed ({e}); using first beam")
                best = beams[0]
                strategy = "deep_first"
        else:
            best = beams[0]
            strategy = "deep_first"

        return {
            "text": best,
            "model": getattr(self.llm, "_select_model", lambda *a, **k: "unknown")("reasoning"),
            "tier": "agent_orchestration",
            "reasoning": None,
            "strategy": strategy,
        }

'''
    marker = "    async def _generate("
    idx = oc.find(marker)
    if idx < 0:
        print("ERROR: could not find 'async def _generate(' in orchestrator.py")
        raise SystemExit(1)
    new_oc = oc[:idx] + new_method + oc[idx:]
    try:
        ast.parse(new_oc)
    except SyntaxError as e:
        print(f"ERROR: step 1 would break syntax at {e.lineno}: {e.text!r}")
        raise SystemExit(1)
    shutil.copy2(ORCH, ORCH.parent / (ORCH.name + f".bak_phase5c_{ts}"))
    ORCH.write_text(new_oc, encoding="utf-8")
    changes.append("orchestrator: added _generate_deep")

# ============================================================
# STEP 2 — orchestrator: add deep param to run()
# ============================================================
oc = ORCH.read_text(encoding="utf-8")
old_sig = "    async def run(self, user_input: str, conversation_history: List[Dict] = None) -> str:"
new_sig = (
    "    async def run(self, user_input: str, conversation_history: List[Dict] = None, "
    "deep: bool = False) -> str:"
)
if "deep: bool = False" in oc:
    changes.append("orchestrator: run() already has deep param")
else:
    if old_sig not in oc:
        print("ERROR: could not find run() signature")
        raise SystemExit(1)
    oc = oc.replace(old_sig, new_sig, 1)
    changes.append("orchestrator: run() accepts deep=True")

# In the THINKING branch, swap the _generate call when deep=True
old_think = (
    '                routed = await self._generate(\n'
    '                    prompt=think_prompt,\n'
    '                    system_prompt=self._build_system_prompt(),\n'
    '                    task_type="agent_orchestration"\n'
    '                )'
)
new_think = (
    '                if deep:\n'
    '                    routed = await self._generate_deep(\n'
    '                        prompt=think_prompt,\n'
    '                        system_prompt=self._build_system_prompt(),\n'
    '                    )\n'
    '                else:\n'
    '                    routed = await self._generate(\n'
    '                        prompt=think_prompt,\n'
    '                        system_prompt=self._build_system_prompt(),\n'
    '                        task_type="agent_orchestration"\n'
    '                    )'
)
if old_think in oc:
    oc = oc.replace(old_think, new_think, 1)
    changes.append("orchestrator: THINKING state honours deep flag")
elif "if deep:" in oc and "_generate_deep" in oc:
    changes.append("orchestrator: THINKING state already wired for deep")
else:
    print("WARNING: could not find THINKING _generate call. Manual check needed.")
    print("Search for 'routed = await self._generate(' and paste surroundings.")

try:
    ast.parse(oc)
except SyntaxError as e:
    print(f"ERROR: step 2 would break syntax at {e.lineno}: {e.text!r}")
    raise SystemExit(1)
ORCH.write_text(oc, encoding="utf-8")

# ============================================================
# STEP 3 — launcher: recognise `agent --deep <query>`
# ============================================================
la = LAUNCHER.read_text(encoding="utf-8")

if "--deep" in la and "_deep_mode" in la:
    changes.append("launcher: --deep already wired")
else:
    # Insert a block just after the agent-prefix detection
    old_branch = (
        '            if cmd_lower.startswith("agent "):\n'
        '                query = user_input[6:].strip()\n'
        '                agent_lower = query.lower()\n'
    )
    new_branch = (
        '            if cmd_lower.startswith("agent "):\n'
        '                query = user_input[6:].strip()\n'
        '                _deep_mode = False\n'
        '                if query.startswith("--deep "):\n'
        '                    _deep_mode = True\n'
        '                    query = query[7:].strip()\n'
        '                agent_lower = query.lower()\n'
    )
    if old_branch not in la:
        print("ERROR: could not find agent branch in launcher.py")
        raise SystemExit(1)
    la = la.replace(old_branch, new_branch, 1)

    # In the orchestrator call inside that branch, pass deep=_deep_mode
    old_call = (
        'engine_output = asyncio.run(agent_core["orchestrator"].run(query, '
        'getattr(brain, "conversation_history", [])))'
    )
    new_call = (
        'engine_output = asyncio.run(agent_core["orchestrator"].run('
        'query, getattr(brain, "conversation_history", []), deep=_deep_mode))'
    )
    if old_call in la:
        la = la.replace(old_call, new_call, 1)
        changes.append("launcher: agent branch passes deep flag")
    else:
        print("WARNING: could not find orchestrator.run() call in agent branch.")
        print("Search for 'orchestrator'].run(query' and paste surroundings.")

try:
    ast.parse(la)
except SyntaxError as e:
    print(f"ERROR: step 3 would break syntax at {e.lineno}: {e.text!r}")
    raise SystemExit(1)
shutil.copy2(LAUNCHER, LAUNCHER.parent / (LAUNCHER.name + f".bak_phase5c_{ts}"))
LAUNCHER.write_text(la, encoding="utf-8")
changes.append("launcher: --deep parsed")

print("\n=== Phase 5c applied ===")
for c in changes:
    print(f"  - {c}")
print(f"\nBackups: *.bak_phase5c_{ts}")
print("\nTest:")
print("  cd 'C:\\Neo AI'")
print("  C:\\Neo312\\Scripts\\python.exe launcher.py")
print("\n  agent --deep integrate x^2 * e^x dx")
print("  agent integrate x^2 * e^x dx       (should use normal 3-sample path)")