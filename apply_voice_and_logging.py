"""
apply_voice_and_logging.py

Two fixes in launcher.py:
  1. Add log_interaction() to the `agent` path so session-end actually distills.
  2. Add `voice-chat` and `voice-say` commands.

Run from C:\\Neo AI:  C:\\Neo312\\Scripts\\python.exe apply_voice_and_logging.py
Idempotent.
"""

import ast
import pathlib
import shutil
import time

ts = int(time.time())
LAUNCH = pathlib.Path("launcher.py")
if not LAUNCH.exists():
    print("ERROR: launcher.py not found. Run from C:\\Neo AI\\")
    raise SystemExit(1)

src = LAUNCH.read_text(encoding="utf-8")
orig = src
changes = []

# ---- 1. Log interaction in the agent path ----
if "personal_memory import log_interaction" not in src:
    anchor = (
        '                print("[Neo] Agent mode engaged...")\n'
        '                engine_output = asyncio.run(agent_core["orchestrator"].run(query, getattr(brain, "conversation_history", []), deep=_deep_mode))'
    )
    # Find the point right before `print(engine_output)` inside the agent block
    marker = '                print(engine_output)\n                continue\n'
    insert = (
        '                # Log interaction for personal memory (agent path)\n'
        '                try:\n'
        '                    from core.personal_memory import log_interaction as _pm_log\n'
        '                    _brain_impl = getattr(brain, "_brain", brain)\n'
        '                    _sid = getattr(_brain_impl, "session_id", None)\n'
        '                    if _sid:\n'
        '                        _pm_log(_sid, query, engine_output, model_used="agent_orchestrator")\n'
        '                except Exception:\n'
        '                    pass\n'
        '                print(engine_output)\n'
        '                continue\n'
    )
    # Only apply if anchor found and marker present
    if anchor in src and marker in src:
        src = src.replace(marker, insert, 1)
        changes.append("launcher: log_interaction in agent path")
    else:
        print("WARNING: agent block anchors not found")

# ---- 2. voice-chat and voice-say commands ----
if 'cmd_lower == "voice-chat"' not in src:
    anchor = '            if cmd_lower == "stats":'
    insert = (
        '            if cmd_lower == "voice-chat":\n'
        '                try:\n'
        '                    from core.voice_loop import VoiceLoop\n'
        '                    vl = VoiceLoop(brain, agent_core)\n'
        '                    vl.run()\n'
        '                except Exception as _e:\n'
        '                    print(f"[Voice] Error: {_e}")\n'
        '                continue\n'
        '\n'
        '            if cmd_lower.startswith("voice-say "):\n'
        '                try:\n'
        '                    from core.voice_loop import speak_text\n'
        '                    speak_text(user_input[10:].strip())\n'
        '                except Exception as _e:\n'
        '                    print(f"[Voice] Error: {_e}")\n'
        '                continue\n'
        '\n'
        '            if cmd_lower == "stats":'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("launcher: voice-chat + voice-say commands")
    else:
        print("WARNING: stats anchor not found")

# ---- 3. Help banner entries ----
if "voice-chat" not in src.split("commands = [")[1].split("]")[0]:
    anchor = '"- session-end   (distill this session into personal profile)",'
    insert = (
        '"- session-end   (distill this session into personal profile)",\n'
        '        "- voice-chat    (continuous voice-to-voice conversation)",\n'
        '        "- voice-say <text>  (speak text via TTS)",'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("launcher: help banner entries")

if src == orig:
    print("No changes needed (already applied).")
    raise SystemExit(0)

try:
    ast.parse(src)
except SyntaxError as e:
    print(f"ERROR: launcher.py would break at line {e.lineno}: {e.text!r}")
    print("File NOT modified.")
    raise SystemExit(1)

shutil.copy2(LAUNCH, LAUNCH.parent / (LAUNCH.name + f".bak_voice_{ts}"))
LAUNCH.write_text(src, encoding="utf-8")

print(f"✅ Patched launcher.py")
print()
for c in changes:
    print(f"  - {c}")
print()
print(f"Backup: launcher.py.bak_voice_{ts}")