from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "voiceover_studio.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_url TEXT,
                source_lang TEXT NOT NULL DEFAULT 'pt',
                target_lang TEXT NOT NULL DEFAULT 'en',
                status TEXT NOT NULL DEFAULT 'created',
                stage TEXT NOT NULL DEFAULT 'idle',
                progress REAL NOT NULL DEFAULT 0.0,
                error TEXT,
                error_code TEXT,
                language_warning TEXT,
                duration REAL NOT NULL DEFAULT 0.0,
                is_video INTEGER NOT NULL DEFAULT 1,
                media_path TEXT,
                original_audio_path TEXT,
                stt_audio_path TEXT,
                voiceover_path TEXT,
                export_path TEXT,
                proxy_used INTEGER NOT NULL DEFAULT 0,
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS speakers (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                speaker_index INTEGER NOT NULL,
                label TEXT NOT NULL,
                color TEXT NOT NULL,
                voice_mode TEXT NOT NULL DEFAULT 'stock',
                stock_voice_id TEXT,
                stock_voice_name TEXT,
                ref_audio_path TEXT,
                ref_text TEXT,
                ref_start REAL,
                ref_end REAL,
                ref_duration REAL DEFAULT 0.0,
                utterance_count INTEGER NOT NULL DEFAULT 0,
                speaking_seconds REAL NOT NULL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS utterances (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                speaker_id TEXT NOT NULL REFERENCES speakers(id) ON DELETE CASCADE,
                start_time REAL NOT NULL,
                end_time REAL NOT NULL,
                source_text TEXT NOT NULL,
                translated_text TEXT NOT NULL DEFAULT '',
                tts_status TEXT NOT NULL DEFAULT 'pending',
                tts_audio_path TEXT,
                tts_duration REAL DEFAULT 0.0,
                speed_ratio REAL DEFAULT 1.0,
                error TEXT
            );

            CREATE TABLE IF NOT EXISTS merge_history (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                snapshot_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS default_voices (
                slot_index INTEGER PRIMARY KEY,
                voice_mode TEXT NOT NULL DEFAULT 'stock',
                voice_id TEXT NOT NULL,
                voice_name TEXT NOT NULL,
                sample_url TEXT,
                ref_audio_path TEXT,
                ref_text TEXT,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS saved_voices (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                voice_mode TEXT NOT NULL DEFAULT 'stock',
                voice_id TEXT,
                sample_url TEXT,
                ref_audio_path TEXT,
                ref_text TEXT,
                created_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_speakers_project ON speakers(project_id);
            CREATE INDEX IF NOT EXISTS idx_utterances_project_seq ON utterances(project_id, seq);
            CREATE INDEX IF NOT EXISTS idx_merge_history_project ON merge_history(project_id, created_at);
            """
        )
        # Safe migrations for existing SQLite databases
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        if "language_warning" not in cols:
            conn.execute("ALTER TABLE projects ADD COLUMN language_warning TEXT")
        if "start_from_seconds" not in cols:
            conn.execute("ALTER TABLE projects ADD COLUMN start_from_seconds REAL DEFAULT 0.0")
        conn.commit()
    finally:
        conn.close()


def project_dir(project_id: str) -> Path:
    d = DATA_DIR / "projects" / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_project(
    title: str,
    source_type: str,
    source_url: str | None = None,
    source_lang: str = "pt",
    target_lang: str = "en",
    is_demo: bool = False,
) -> dict[str, Any]:
    now = time.time()
    pid = f"proj_{uuid.uuid4().hex[:10]}"
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO projects (
                id, title, source_type, source_url, source_lang, target_lang,
                status, stage, progress, is_demo, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'created', 'idle', 0.0, ?, ?, ?)
            """,
            (pid, title, source_type, source_url, source_lang, target_lang, int(is_demo), now, now),
        )
        conn.commit()
    finally:
        conn.close()
    project_dir(pid)
    return get_project(pid)  # type: ignore[return-value]


def update_project(project_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_project(project_id)
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [project_id]
    conn = get_conn()
    try:
        conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
        conn.commit()
    finally:
        conn.close()
    return get_project(project_id)


def get_project(project_id: str) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_projects() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def delete_project(project_id: str) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.commit()
    finally:
        conn.close()


def get_speakers(project_id: str) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM speakers WHERE project_id = ? ORDER BY speaker_index ASC",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def upsert_speakers(project_id: str, speakers: list[dict[str, Any]]) -> None:
    conn = get_conn()
    try:
        for sp in speakers:
            conn.execute(
                """
                INSERT INTO speakers (
                    id, project_id, speaker_index, label, color, voice_mode,
                    stock_voice_id, stock_voice_name, ref_audio_path, ref_text,
                    ref_start, ref_end, ref_duration, utterance_count, speaking_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    label=excluded.label,
                    voice_mode=excluded.voice_mode,
                    stock_voice_id=excluded.stock_voice_id,
                    stock_voice_name=excluded.stock_voice_name,
                    ref_audio_path=excluded.ref_audio_path,
                    ref_text=excluded.ref_text,
                    ref_start=excluded.ref_start,
                    ref_end=excluded.ref_end,
                    ref_duration=excluded.ref_duration,
                    utterance_count=excluded.utterance_count,
                    speaking_seconds=excluded.speaking_seconds
                """,
                (
                    sp["id"],
                    project_id,
                    sp["speaker_index"],
                    sp["label"],
                    sp["color"],
                    sp.get("voice_mode", "clone"),
                    sp.get("stock_voice_id"),
                    sp.get("stock_voice_name"),
                    sp.get("ref_audio_path"),
                    sp.get("ref_text"),
                    sp.get("ref_start"),
                    sp.get("ref_end"),
                    round(float(sp.get("ref_duration", 0.0)), 1),
                    int(sp.get("utterance_count", 0)),
                    round(float(sp.get("speaking_seconds", 0.0)), 1),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def update_speaker(speaker_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return None
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [speaker_id]
    conn = get_conn()
    try:
        conn.execute(f"UPDATE speakers SET {cols} WHERE id = ?", vals)
        # Mark utterances for this speaker pending if voice settings changed
        if any(k in fields for k in ("voice_mode", "stock_voice_id")):
            conn.execute(
                "UPDATE utterances SET tts_status = 'pending' WHERE speaker_id = ?",
                (speaker_id,),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM speakers WHERE id = ?", (speaker_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def has_undo_merge(project_id: str) -> bool:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT 1 FROM merge_history WHERE project_id = ? LIMIT 1", (project_id,)
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def merge_speakers(project_id: str, source_speaker_id: str, target_speaker_id: str) -> None:
    conn = get_conn()
    try:
        # Save undo snapshot before merging
        prev_speakers = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM speakers WHERE project_id = ? ORDER BY speaker_index ASC",
                (project_id,),
            ).fetchall()
        ]
        prev_utts = [
            {"id": r["id"], "speaker_id": r["speaker_id"], "tts_status": r["tts_status"]}
            for r in conn.execute(
                "SELECT id, speaker_id, tts_status FROM utterances WHERE project_id = ?",
                (project_id,),
            ).fetchall()
        ]
        snapshot = json.dumps({"speakers": prev_speakers, "utterances": prev_utts})
        conn.execute(
            "INSERT INTO merge_history (id, project_id, snapshot_json, created_at) VALUES (?, ?, ?, ?)",
            (f"mrg_{uuid.uuid4().hex[:8]}", project_id, snapshot, time.time()),
        )

        conn.execute(
            "UPDATE utterances SET speaker_id = ?, tts_status = 'pending' WHERE project_id = ? AND speaker_id = ?",
            (target_speaker_id, project_id, source_speaker_id),
        )
        conn.execute("DELETE FROM speakers WHERE project_id = ? AND id = ?", (project_id, source_speaker_id))
        stats = conn.execute(
            """
            SELECT COUNT(*) AS cnt, COALESCE(SUM(end_time - start_time), 0) AS secs
            FROM utterances WHERE project_id = ? AND speaker_id = ?
            """,
            (project_id, target_speaker_id),
        ).fetchone()
        conn.execute(
            "UPDATE speakers SET utterance_count = ?, speaking_seconds = ? WHERE id = ?",
            (int(stats["cnt"]), round(float(stats["secs"]), 1), target_speaker_id),
        )
        conn.commit()
    finally:
        conn.close()


def undo_last_merge(project_id: str) -> bool:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT id, snapshot_json FROM merge_history WHERE project_id = ? ORDER BY created_at DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        if not row:
            return False
        snap = json.loads(row["snapshot_json"])
        for sp in snap["speakers"]:
            conn.execute(
                """
                INSERT INTO speakers (
                    id, project_id, speaker_index, label, color, voice_mode,
                    stock_voice_id, stock_voice_name, ref_audio_path, ref_text,
                    ref_start, ref_end, ref_duration, utterance_count, speaking_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    utterance_count=excluded.utterance_count,
                    speaking_seconds=excluded.speaking_seconds,
                    label=excluded.label
                """,
                (
                    sp["id"],
                    sp["project_id"],
                    sp["speaker_index"],
                    sp["label"],
                    sp["color"],
                    sp["voice_mode"],
                    sp["stock_voice_id"],
                    sp["stock_voice_name"],
                    sp["ref_audio_path"],
                    sp["ref_text"],
                    sp["ref_start"],
                    sp["ref_end"],
                    round(float(sp.get("ref_duration") or 0.0), 1),
                    int(sp.get("utterance_count") or 0),
                    round(float(sp.get("speaking_seconds") or 0.0), 1),
                ),
            )
        for u in snap["utterances"]:
            conn.execute(
                "UPDATE utterances SET speaker_id = ?, tts_status = ? WHERE id = ?",
                (u["speaker_id"], u["tts_status"], u["id"]),
            )
        conn.execute("DELETE FROM merge_history WHERE id = ?", (row["id"],))
        conn.commit()
        return True
    finally:
        conn.close()


def replace_utterances(project_id: str, utterances: list[dict[str, Any]]) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM utterances WHERE project_id = ?", (project_id,))
        conn.executemany(
            """
            INSERT INTO utterances (
                id, project_id, seq, speaker_id, start_time, end_time,
                source_text, translated_text, tts_status, tts_audio_path, tts_duration, speed_ratio
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    u["id"],
                    project_id,
                    u["seq"],
                    u["speaker_id"],
                    u["start_time"],
                    u["end_time"],
                    u["source_text"],
                    u.get("translated_text", ""),
                    u.get("tts_status", "pending"),
                    u.get("tts_audio_path"),
                    u.get("tts_duration", 0.0),
                    u.get("speed_ratio", 1.0),
                )
                for u in utterances
            ],
        )
        conn.commit()
    finally:
        conn.close()


def get_utterances(project_id: str) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM utterances WHERE project_id = ? ORDER BY seq ASC",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_utterance(utterance_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return None
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [utterance_id]
    conn = get_conn()
    try:
        conn.execute(f"UPDATE utterances SET {cols} WHERE id = ?", vals)
        conn.commit()
        row = conn.execute("SELECT * FROM utterances WHERE id = ?", (utterance_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_default_voices() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM default_voices ORDER BY slot_index ASC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_default_voice(
    slot_index: int,
    voice_id: str,
    voice_name: str,
    voice_mode: str = "stock",
    sample_url: str | None = None,
    ref_audio_path: str | None = None,
    ref_text: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO default_voices (
                slot_index, voice_mode, voice_id, voice_name, sample_url, ref_audio_path, ref_text, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slot_index) DO UPDATE SET
                voice_mode = excluded.voice_mode,
                voice_id = excluded.voice_id,
                voice_name = excluded.voice_name,
                sample_url = excluded.sample_url,
                ref_audio_path = excluded.ref_audio_path,
                ref_text = excluded.ref_text,
                updated_at = excluded.updated_at
            """,
            (slot_index, voice_mode, voice_id, voice_name, sample_url, ref_audio_path, ref_text, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM default_voices WHERE slot_index = ?", (slot_index,)).fetchone()
        return dict(row)  # type: ignore[arg-type]
    finally:
        conn.close()


def list_saved_voices() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM saved_voices ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def save_voice_preset(
    name: str,
    voice_mode: str = "stock",
    voice_id: str | None = None,
    sample_url: str | None = None,
    ref_audio_path: str | None = None,
    ref_text: str | None = None,
    preset_id: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    vid = preset_id or f"saved_{uuid.uuid4().hex[:10]}"
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO saved_voices (
                id, name, voice_mode, voice_id, sample_url, ref_audio_path, ref_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                voice_mode = excluded.voice_mode,
                voice_id = excluded.voice_id,
                sample_url = excluded.sample_url,
                ref_audio_path = excluded.ref_audio_path,
                ref_text = excluded.ref_text
            """,
            (vid, name, voice_mode, voice_id, sample_url, ref_audio_path, ref_text, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM saved_voices WHERE id = ?", (vid,)).fetchone()
        return dict(row)  # type: ignore[arg-type]
    finally:
        conn.close()


def get_saved_voice(preset_id: str) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM saved_voices WHERE id = ?", (preset_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()
