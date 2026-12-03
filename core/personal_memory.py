"""
core/personal_memory.py

Per-user learning system. Three layers:

1. Interaction log    — every (query, response) in SQLite
2. Session summaries  — distilled patterns per session (via Groq LLM)
3. Personal profile   — merged, deduplicated patterns across sessions

The profile is injected into the system prompt at every call, so Neo
"knows" the user without retraining.
"""

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


def _db_path() -> Path:
    return Path(__file__).resolve().parent.parent / "brain.db"


def init_db() -> None:
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS pm_interactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            user_input TEXT NOT NULL,
            assistant_response TEXT NOT NULL,
            model_used TEXT,
            latency_ms INTEGER,
            user_feedback TEXT,
            correction TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS pm_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL UNIQUE,
            summary TEXT NOT NULL,
            patterns_json TEXT NOT NULL,
            turn_count INTEGER,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS pm_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            confidence REAL DEFAULT 0.5,
            evidence_count INTEGER DEFAULT 1,
            first_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_updated DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(category, key)
        )
    """)

    c.execute("CREATE INDEX IF NOT EXISTS idx_pm_int_session ON pm_interactions(session_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_pm_prof_cat ON pm_profile(category)")
    conn.commit()
    conn.close()


def log_interaction(session_id, user_input, assistant_response,
                    model_used=None, latency_ms=None) -> int:
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()
    c.execute("""
        INSERT INTO pm_interactions
            (session_id, user_input, assistant_response, model_used, latency_ms)
        VALUES (?, ?, ?, ?, ?)
    """, (session_id, user_input, assistant_response, model_used, latency_ms))
    row_id = c.lastrowid
    conn.commit()
    conn.close()
    return row_id


def update_last_feedback(session_id, feedback):
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()
    c.execute("""
        UPDATE pm_interactions SET user_feedback = ?
        WHERE id = (SELECT MAX(id) FROM pm_interactions WHERE session_id = ?)
    """, (feedback, session_id))
    conn.commit()
    conn.close()


def update_last_correction(session_id, correction):
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()
    c.execute("""
        UPDATE pm_interactions SET correction = ?
        WHERE id = (SELECT MAX(id) FROM pm_interactions WHERE session_id = ?)
    """, (correction, session_id))
    conn.commit()
    conn.close()


def get_session_transcript(session_id) -> List[Dict]:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute("SELECT * FROM pm_interactions WHERE session_id = ? ORDER BY id ASC", (session_id,))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows


DISTILL_PROMPT = """You are analyzing a conversation session between a user and an AI assistant named Neo.

Extract PATTERNS about how the user communicates, what they prefer, and where Neo fell short.

Return ONLY valid JSON (no markdown, no preamble):
{
  "vocabulary": [{"term": "...", "meaning": "...", "confidence": 0.0}],
  "preferences": [{"topic": "...", "preference": "...", "confidence": 0.0}],
  "corrections": [{"neo_said": "...", "user_meant": "...", "context": "..."}],
  "recurring_topics": [{"topic": "...", "count": 0}],
  "style_notes": [{"observation": "...", "confidence": 0.0}],
  "session_summary": "..."
}

Rules:
- ONLY observations with CLEAR evidence in transcript
- "corrections" = user said "no"/"wrong"/"actually X" or rephrased the same question
- "style_notes" = HOW they ask (direct vs exploratory, technical vs casual, examples, etc.)
- "vocabulary" = non-standard terms, acronyms, code-switching (e.g. Swahili in English)
- Empty arrays if no evidence. Do NOT invent.
- Confidence 0.0-1.0; 0.5 for single observation, 0.9 for repeated clear signal
- session_summary = 2-3 sentences describing what user worked on

TRANSCRIPT:
{transcript}
"""


def distill_session(session_id, llm_router=None, api_key=None) -> Optional[Dict]:
    rows = get_session_transcript(session_id)
    if not rows:
        print(f"[PersonalMemory] No interactions for session {session_id[:8]}")
        return None

    lines = []
    for r in rows:
        lines.append(f"USER: {r['user_input']}")
        lines.append(f"NEO: {r['assistant_response'][:500]}")
        if r.get("user_feedback"):
            lines.append(f"[feedback: {r['user_feedback']}]")
        if r.get("correction"):
            lines.append(f"[correction: {r['correction']}]")
        lines.append("")
    transcript = "\n".join(lines)
    if len(transcript) > 30000:
        transcript = transcript[-30000:]

    prompt = DISTILL_PROMPT.replace("{transcript}", transcript)

    try:
        import requests
        key = api_key or os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            print("[PersonalMemory] GROQ_API_KEY missing; distill skipped")
            return None

        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": "openai/gpt-oss-120b",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "max_tokens": 2000,
            },
            timeout=60,
        )
        if r.status_code != 200:
            print(f"[PersonalMemory] Distill HTTP {r.status_code}: {r.text[:200]}")
            return None

        msg = r.json()["choices"][0]["message"]
        content = (msg.get("content") or "").strip()
        if not content:
            content = (msg.get("reasoning") or "").strip()
        if not content:
            print("[PersonalMemory] Empty distill response")
            return None

        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            print(f"[PersonalMemory] No JSON in response: {content[:200]}")
            return None

        patterns = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        print(f"[PersonalMemory] JSON parse error: {e}")
        return None
    except Exception as e:
        print(f"[PersonalMemory] Distill error: {type(e).__name__}: {e}")
        return None

    summary = patterns.get("session_summary", "")
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()
    c.execute("""
        INSERT OR REPLACE INTO pm_sessions
            (session_id, summary, patterns_json, turn_count)
        VALUES (?, ?, ?, ?)
    """, (session_id, summary, json.dumps(patterns), len(rows)))
    conn.commit()
    conn.close()

    merge_patterns_into_profile(patterns)

    n_corr = len(patterns.get("corrections", []))
    n_pref = len(patterns.get("preferences", []))
    n_vocab = len(patterns.get("vocabulary", []))
    print(f"[PersonalMemory] Distilled: {len(rows)} turns, "
          f"{n_corr} corrections, {n_pref} prefs, {n_vocab} vocab")
    return patterns


def merge_patterns_into_profile(patterns: Dict) -> None:
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()

    def upsert(category, key, value, confidence):
        c.execute("SELECT id, confidence, evidence_count FROM pm_profile WHERE category = ? AND key = ?",
                  (category, key))
        row = c.fetchone()
        if row:
            new_conf = min(1.0, row[1] + (confidence * 0.3))
            c.execute("""
                UPDATE pm_profile
                SET confidence = ?, evidence_count = ?, value = ?, last_updated = ?
                WHERE id = ?
            """, (new_conf, row[2] + 1, value, datetime.now(), row[0]))
        else:
            c.execute("""
                INSERT INTO pm_profile (category, key, value, confidence, evidence_count)
                VALUES (?, ?, ?, ?, 1)
            """, (category, key, value, confidence))

    for v in patterns.get("vocabulary", []):
        if v.get("term"):
            upsert("vocabulary", v["term"][:100], v.get("meaning", ""), float(v.get("confidence", 0.5)))

    for p in patterns.get("preferences", []):
        if p.get("topic"):
            upsert("preference", p["topic"][:100], p.get("preference", ""), float(p.get("confidence", 0.5)))

    for x in patterns.get("corrections", []):
        key = (x.get("neo_said") or "")[:100]
        val = x.get("user_meant") or ""
        if key and val:
            upsert("correction", key, val, 0.7)

    for s in patterns.get("style_notes", []):
        obs = s.get("observation", "")
        if obs:
            upsert("style", obs[:100], "observed", float(s.get("confidence", 0.5)))

    for t in patterns.get("recurring_topics", []):
        if t.get("topic"):
            upsert("topic", t["topic"][:100], str(t.get("count", 1)), 0.5)

    conn.commit()
    conn.close()


def get_profile_addendum(min_confidence=0.5) -> str:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    sections = []

    def fetch(cat, limit=10):
        c.execute("""
            SELECT key, value, confidence, evidence_count FROM pm_profile
            WHERE category = ? AND confidence >= ?
            ORDER BY confidence DESC, evidence_count DESC
            LIMIT ?
        """, (cat, min_confidence, limit))
        return [dict(r) for r in c.fetchall()]

    corrections = fetch("correction", 10)
    if corrections:
        sections.append("### Corrections from past sessions (IMPORTANT — do not repeat)")
        for x in corrections:
            sections.append(f"- When you said \"{x['key']}\", correct was: {x['value']}")

    prefs = fetch("preference", 10)
    if prefs:
        sections.append("\n### User's stated preferences")
        for x in prefs:
            sections.append(f"- {x['key']}: {x['value']}")

    vocab = fetch("vocabulary", 10)
    if vocab:
        sections.append("\n### User's vocabulary / code-switching")
        for x in vocab:
            sections.append(f"- \"{x['key']}\" means: {x['value']}")

    styles = fetch("style", 8)
    if styles:
        sections.append("\n### Communication style")
        for x in styles:
            sections.append(f"- {x['key']}")

    conn.close()
    if not sections:
        return ""
    return "## PERSONAL CONTEXT (learned from past sessions)\n\n" + "\n".join(sections)


def get_profile_stats() -> Dict:
    conn = sqlite3.connect(_db_path())
    c = conn.cursor()
    stats = {}
    for cat in ("vocabulary", "preference", "correction", "style", "topic"):
        c.execute("SELECT COUNT(*) FROM pm_profile WHERE category = ?", (cat,))
        stats[cat] = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM pm_sessions")
    stats["sessions"] = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM pm_interactions")
    stats["interactions"] = c.fetchone()[0]
    conn.close()
    return stats