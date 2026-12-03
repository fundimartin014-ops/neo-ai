"""
apply_personal_memory.py — wires personal_memory into fundibrain.py and launcher.py.

Run from C:\\Neo AI:  C:\\Neo312\\Scripts\\python.exe apply_personal_memory.py

Makes 8 small edits across 2 files. Creates timestamped backups.
Idempotent — safe to re-run.
"""

import ast
import pathlib
import shutil
import time

ts = int(time.time())
changes = []

# =====================================================================
# fundibrain.py
# =====================================================================
FUND = pathlib.Path("fundibrain.py")
if not FUND.exists():
    print("ERROR: fundibrain.py not found. Run from C:\\Neo AI\\")
    raise SystemExit(1)

src = FUND.read_text(encoding="utf-8")
orig = src

# 1. Add session_id + init before STABLE CORE ONLINE banner
if "self.session_id" not in src:
    anchor = '        print("[Neo] STABLE CORE ONLINE")'
    insert = (
        '        # ---- Personal memory: session ID + init ----\n'
        '        import uuid as _uuid\n'
        '        self.session_id = _uuid.uuid4().hex[:16]\n'
        '        try:\n'
        '            from core.personal_memory import init_db as _pm_init, get_profile_addendum as _pm_get\n'
        '            _pm_init()\n'
        '            _pm_prof = _pm_get()\n'
        '            if _pm_prof:\n'
        '                print(f"[FundiBrain] Personal context loaded ({len(_pm_prof)} chars)")\n'
        '            else:\n'
        '                print("[FundiBrain] Personal context empty (first session)")\n'
        '        except Exception as _e:\n'
        '            print(f"[FundiBrain] Personal memory init failed: {_e}")\n'
        '        print(f"[FundiBrain] Session ID: {self.session_id}")\n'
        '\n'
        '        print("[Neo] STABLE CORE ONLINE")'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("fundibrain: session_id + init")
    else:
        print("WARNING: STABLE CORE ONLINE anchor not found")

# 2. Profile injection before reasoning_router block
if "personal context injection" not in src.lower() and "_sys_prompt" not in src:
    anchor = (
        '        # NEW: Use reasoning router if available\n'
        '        if self.reasoning_router:'
    )
    insert = (
        '        # ---- Personal context injection ----\n'
        '        _sys_prompt = "You are Neo, a precise AI assistant with deep reasoning capabilities."\n'
        '        try:\n'
        '            from core.personal_memory import get_profile_addendum as _pm_get2\n'
        '            _pm_pctx = _pm_get2()\n'
        '            if _pm_pctx:\n'
        '                _sys_prompt = _sys_prompt + "\\n\\n" + _pm_pctx\n'
        '        except Exception:\n'
        '            pass\n'
        '\n'
        '        # NEW: Use reasoning router if available\n'
        '        if self.reasoning_router:'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("fundibrain: profile injection block")
    else:
        print("WARNING: reasoning_router anchor not found")

# 3. Use _sys_prompt in the reasoning_router.generate call
old_sp = 'system_prompt="You are Neo, a precise AI assistant with deep reasoning capabilities.",'
if old_sp in src:
    src = src.replace(old_sp, 'system_prompt=_sys_prompt,', 1)
    changes.append("fundibrain: system_prompt uses profile")

# 4. Log interaction after update_conversation
if "personal_memory import log_interaction" not in src:
    anchor = (
        '        self.update_conversation(clean_text, best)\n'
        '        self.last_question = clean_text'
    )
    insert = (
        '        self.update_conversation(clean_text, best)\n'
        '        try:\n'
        '            from core.personal_memory import log_interaction as _pm_log\n'
        '            _pm_log(self.session_id, clean_text, best, model_used=model_used)\n'
        '        except Exception as _e:\n'
        '            print(f"[PersonalMemory] Log error: {_e}")\n'
        '        self.last_question = clean_text'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("fundibrain: log_interaction")
    else:
        print("WARNING: update_conversation anchor not found")

# 5. Add session_end() method before get_stats
if "def session_end" not in src:
    anchor = (
        '    def get_stats(self):\n'
        '        """Return system stats for launcher display."""'
    )
    insert = (
        '    def session_end(self):\n'
        '        """Distill this session into the personal profile."""\n'
        '        try:\n'
        '            from core.personal_memory import (\n'
        '                distill_session, get_profile_stats,\n'
        '                get_session_transcript as _get_tx,\n'
        '            )\n'
        '            _tx = _get_tx(self.session_id)\n'
        '            if not _tx:\n'
        '                print("[FundiBrain] Nothing to distill (no interactions this session)")\n'
        '                return\n'
        '            print(f"[FundiBrain] Distilling {len(_tx)} interactions (~5-10s)...")\n'
        '            patterns = distill_session(self.session_id, self.mini_llm)\n'
        '            if patterns:\n'
        '                stats = get_profile_stats()\n'
        '                print(f"[FundiBrain] Profile updated: {stats}")\n'
        '            else:\n'
        '                print("[FundiBrain] Distillation returned nothing")\n'
        '        except Exception as _e:\n'
        '            print(f"[FundiBrain] Session end error: {type(_e).__name__}: {_e}")\n'
        '\n'
        '    def get_stats(self):\n'
        '        """Return system stats for launcher display."""'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("fundibrain: session_end() method")
    else:
        print("WARNING: get_stats anchor not found")

if src != orig:
    try:
        ast.parse(src)
    except SyntaxError as e:
        print(f"ERROR: fundibrain.py would break at line {e.lineno}: {e.text!r}")
        print("File NOT modified.")
        raise SystemExit(1)
    shutil.copy2(FUND, FUND.parent / (FUND.name + f".bak_pm_{ts}"))
    FUND.write_text(src, encoding="utf-8")
    print(f"✅ Patched fundibrain.py")
else:
    print("fundibrain.py: no changes")

# =====================================================================
# launcher.py
# =====================================================================
LAUNCH = pathlib.Path("launcher.py")
if not LAUNCH.exists():
    print("ERROR: launcher.py not found")
    raise SystemExit(1)

src = LAUNCH.read_text(encoding="utf-8")
orig = src

# 1. Help banner entry
if "- session-end" not in src:
    anchor = '"- personality <friendly|professional|strict|mentor|analyst|creative>",'
    insert = (
        '"- personality <friendly|professional|strict|mentor|analyst|creative>",\n'
        '        "- session-end   (distill this session into personal profile)",'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("launcher: help banner")
    else:
        print("WARNING: help banner anchor not found")

# 2. session-end CLI command
if 'cmd_lower == "session-end"' not in src:
    anchor = '            if cmd_lower == "stats":'
    insert = (
        '            if cmd_lower == "session-end":\n'
        '                try:\n'
        '                    _brain_impl = getattr(brain, "_brain", brain)\n'
        '                    if hasattr(_brain_impl, "session_end"):\n'
        '                        _brain_impl.session_end()\n'
        '                        print("[Neo] Session distilled into personal profile.")\n'
        '                    else:\n'
        '                        print("[Neo] session_end() not found on brain")\n'
        '                except Exception as _e:\n'
        '                    print(f"[Neo] session-end error: {_e}")\n'
        '                continue\n'
        '\n'
        '            if cmd_lower == "stats":'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("launcher: session-end command")
    else:
        print("WARNING: stats anchor not found")

# 3. Exit handler — distill before shutdown
if "Distill session before exit" not in src:
    anchor = (
        '            if cmd_lower == "exit":\n'
        '                try:\n'
        '                    if hasattr(brain, "stop_autonomous"):'
    )
    insert = (
        '            if cmd_lower == "exit":\n'
        '                # Distill session before exit\n'
        '                try:\n'
        '                    _brain_impl = getattr(brain, "_brain", brain)\n'
        '                    if hasattr(_brain_impl, "session_end"):\n'
        '                        _brain_impl.session_end()\n'
        '                except Exception:\n'
        '                    pass\n'
        '                try:\n'
        '                    if hasattr(brain, "stop_autonomous"):'
    )
    if anchor in src:
        src = src.replace(anchor, insert, 1)
        changes.append("launcher: exit handler distills")
    else:
        print("WARNING: exit handler anchor not found")

if src != orig:
    try:
        ast.parse(src)
    except SyntaxError as e:
        print(f"ERROR: launcher.py would break at line {e.lineno}: {e.text!r}")
        print("File NOT modified.")
        raise SystemExit(1)
    shutil.copy2(LAUNCH, LAUNCH.parent / (LAUNCH.name + f".bak_pm_{ts}"))
    LAUNCH.write_text(src, encoding="utf-8")
    print(f"✅ Patched launcher.py")
else:
    print("launcher.py: no changes")

print()
print("=== Changes applied ===")
for c in changes:
    print(f"  - {c}")
print()
print(f"Backups: *.bak_pm_{ts}")
print()
print("Test:")
print("  C:\\Neo312\\Scripts\\python.exe launcher.py")
print("  > agent what's 2+2")
print("  > agent If a farmer has 17 sheep and all but 9 die, how many are left?")
print("  > session-end")