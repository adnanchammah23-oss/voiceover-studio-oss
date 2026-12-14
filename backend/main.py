from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from audio_utils import export_dubbed_media, probe_media
from db import (
    DATA_DIR,
    create_project,
    delete_project,
    get_default_voices,
    get_project,
    get_saved_voice,
    get_speakers,
    get_utterances,
    has_undo_merge,
    init_db,
    list_projects,
    list_saved_voices,
    merge_speakers,
    project_dir,
    save_voice_preset,
    set_default_voice,
    undo_last_merge,
    update_project,
    update_speaker,
    update_utterance,
)
from demo import create_demo_project
from pipeline import (
    MAX_DURATION_SECONDS,
    consolidate_project_speakers,
    run_analyze_pipeline,
    run_synthesize_pipeline,
    set_project_speakers_voice_mode,
)
from providers import (
    CURATED_STOCK_VOICES,
    FISH_FREE_MODEL,
    fetch_fish_voice_by_id,
    resolve_stock_voice_id,
    search_fish_stock_voices,
    synthesize_fish_tts,
    validate_deepgram_key,
    validate_fish_key,
)

init_db()

# Reconcile any interrupted jobs left over from a prior server restart
for _p in list_projects():
    if _p.get("status") in ("queued", "processing", "synthesizing"):
        update_project(
            _p["id"],
            status="failed",
            error="Processing was interrupted by a server restart. Click Retry to resume from saved checkpoints.",
            error_code="interrupted",
        )

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB

app = FastAPI(title="Voiceover Studio — Multi-Speaker Video Dubbing Prototype")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000", "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class KeyValidateRequest(BaseModel):
    deepgram_api_key: str | None = None
    fish_api_key: str | None = None


class UrlProjectRequest(BaseModel):
    url: str
    title: str | None = None
    source_lang: str = "pt"
    target_lang: str = "en"
    deepgram_api_key: str | None = None
    proxy_url: str | None = None
    always_use_proxy: bool = False


class RetryRequest(BaseModel):
    deepgram_api_key: str | None = None
    fish_api_key: str | None = None
    proxy_url: str | None = None
    always_use_proxy: bool = False


class SpeakerUpdateRequest(BaseModel):
    label: str | None = None
    voice_mode: str | None = None
    stock_voice_id: str | None = None
    stock_voice_name: str | None = None


class SpeakerMergeRequest(BaseModel):
    source_speaker_id: str
    target_speaker_id: str


class UtteranceUpdateRequest(BaseModel):
    translated_text: str | None = None
    speaker_id: str | None = None


class SynthesizeRequest(BaseModel):
    fish_api_key: str | None = None
    force_regenerate: bool = False
    start_from_seconds: float | None = None


class ExportRequest(BaseModel):
    original_volume: float = 0.15
    voiceover_volume: float = 1.0
    auto_duck: bool = True


def _friendly_url_title(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").replace("www.", "")
    if "youtube.com" in host:
        vid = parse_qs(parsed.query).get("v", [None])[0]
        if vid:
            return f"YouTube Video ({vid})"
    if host == "youtu.be":
        vid = parsed.path.strip("/")
        if vid:
            return f"YouTube Video ({vid})"
    return f"Video from {host or 'URL'}"


def _serialize_project(proj: dict[str, Any]) -> dict[str, Any]:
    pid = proj["id"]
    utts = get_utterances(pid)
    pending_tts_count = sum(1 for u in utts if u.get("tts_status") not in ("done", "skipped"))
    return {
        **proj,
        "has_media": bool(proj.get("media_path") and Path(proj["media_path"]).exists()),
        "has_original_audio": bool(proj.get("original_audio_path") and Path(proj["original_audio_path"]).exists()),
        "has_voiceover": bool(proj.get("voiceover_path") and Path(proj["voiceover_path"]).exists()),
        "has_export": bool(proj.get("export_path") and Path(proj["export_path"]).exists()),
        "can_undo_merge": has_undo_merge(pid),
        "pending_tts_count": pending_tts_count,
        "mix_outdated": bool(proj.get("voiceover_path")) and pending_tts_count > 0,
        "media_url": f"/api/projects/{pid}/media/video" if proj.get("media_path") else None,
        "original_audio_url": f"/api/projects/{pid}/media/original" if proj.get("original_audio_path") else None,
        "voiceover_url": f"/api/projects/{pid}/media/voiceover" if proj.get("voiceover_path") else None,
        "export_url": f"/api/projects/{pid}/media/export" if proj.get("export_path") else None,
    }


def _env_fish_key() -> str:
    return (os.getenv("FISH_API_KEY") or os.getenv("FISH_AUDIO_API_KEY") or "").strip()


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "fish_model": FISH_FREE_MODEL,
        "max_duration_hours": MAX_DURATION_SECONDS // 3600,
        "max_upload_gb": MAX_UPLOAD_BYTES // (1024**3),
        "has_env_deepgram_key": bool(os.getenv("DEEPGRAM_API_KEY")),
        "has_env_fish_key": bool(_env_fish_key()),
        "curated_stock_voices": CURATED_STOCK_VOICES,
    }


@app.post("/api/keys/validate")
async def api_validate_keys(req: KeyValidateRequest) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if req.deepgram_api_key is not None and req.deepgram_api_key.strip():
        ok, msg = await validate_deepgram_key(req.deepgram_api_key)
        out["deepgram"] = {"valid": ok, "message": msg}
    if req.fish_api_key is not None and req.fish_api_key.strip():
        ok, msg = await validate_fish_key(req.fish_api_key)
        out["fish"] = {"valid": ok, "message": msg}
    return out


@app.get("/api/projects")
def api_list_projects() -> list[dict[str, Any]]:
    return [_serialize_project(p) for p in list_projects()]


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    speakers = get_speakers(project_id)
    for sp in speakers:
        sp["speaking_seconds"] = round(float(sp.get("speaking_seconds") or 0.0), 1)
        sp["ref_duration"] = round(float(sp.get("ref_duration") or 0.0), 1)
        sp["ref_audio_url"] = (
            f"/api/projects/{project_id}/speakers/{sp['id']}/reference"
            if sp.get("ref_audio_path") and Path(sp["ref_audio_path"]).exists()
            else None
        )
    utterances = get_utterances(project_id)
    return {
        "project": _serialize_project(proj),
        "speakers": speakers,
        "utterances": utterances,
    }


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str) -> dict[str, bool]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    delete_project(project_id)
    shutil.rmtree(project_dir(project_id), ignore_errors=True)
    return {"deleted": True}


@app.post("/api/projects/demo")
async def api_create_demo() -> dict[str, Any]:
    try:
        proj = await asyncio.to_thread(create_demo_project)
        return api_get_project(proj["id"])
    except Exception as exc:
        msg = re.sub(r"/(?:home|tmp|var|Users|opt)/[^\s:'\"]+", "[local file]", str(exc))
        raise HTTPException(status_code=500, detail=f"Could not create demo project: {msg[:240]}")


@app.post("/api/projects/from-url")
async def api_create_from_url(
    req: UrlProjectRequest,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    dg_key = (req.deepgram_api_key or os.getenv("DEEPGRAM_API_KEY") or "").strip()
    if not dg_key:
        raise HTTPException(
            status_code=400,
            detail="Deepgram API key is required.",
        )
    url = req.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Please enter a valid http(s) video URL.")

    # Fast key validation before creating a project or downloading anything
    ok, msg = await validate_deepgram_key(dg_key)
    if not ok:
        raise HTTPException(status_code=401, detail=msg)

    proj = create_project(
        title=req.title or _friendly_url_title(url),
        source_type="url",
        source_url=url,
        source_lang=req.source_lang,
        target_lang=req.target_lang,
    )
    background_tasks.add_task(
        run_analyze_pipeline,
        proj["id"],
        dg_key,
        req.proxy_url.strip() if req.proxy_url else None,
        req.always_use_proxy,
        None,
    )
    return {"project": _serialize_project(proj)}


@app.post("/api/projects/from-upload")
async def api_create_from_upload(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    source_lang: str = Form("pt"),
    target_lang: str = Form("en"),
    deepgram_api_key: str = Form(""),
) -> dict[str, Any]:
    dg_key = (deepgram_api_key or os.getenv("DEEPGRAM_API_KEY") or "").strip()
    if not dg_key:
        raise HTTPException(
            status_code=400,
            detail="Deepgram API key is required.",
        )

    filename = file.filename or "uploaded_media.mp4"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file type '{ext or 'unknown'}'. "
                "Please upload a video or audio file (MP4, MOV, MKV, WebM, MP3, WAV, M4A, OGG)."
            ),
        )

    ok, msg = await validate_deepgram_key(dg_key)
    if not ok:
        raise HTTPException(status_code=401, detail=msg)

    proj = create_project(
        title=Path(filename).stem,
        source_type="upload",
        source_lang=source_lang,
        target_lang=target_lang,
    )
    pdir = project_dir(proj["id"])
    dest = pdir / f"source{ext}"

    total_bytes = 0
    try:
        with dest.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="File exceeds the 4 GB upload limit. Please compress or trim the video first.",
                    )
                out.write(chunk)

        # Verify the uploaded file is actually readable media before accepting
        try:
            info = await asyncio.to_thread(probe_media, dest)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="This file could not be read as valid audio or video. Please upload a valid MP4, MOV, MP3, WAV, or M4A file.",
            )
        if not info.get("has_audio"):
            raise HTTPException(
                status_code=400,
                detail="This video has no audio track to transcribe. Please upload a file with spoken audio.",
            )
        if info["duration"] <= 0.2:
            raise HTTPException(
                status_code=400,
                detail="No readable audio or video track was found in this file.",
            )
        if info["duration"] > MAX_DURATION_SECONDS:
            hrs = info["duration"] / 3600.0
            raise HTTPException(
                status_code=400,
                detail=f"This file is {hrs:.1f} hours long, exceeding the 4-hour maximum.",
            )
    except HTTPException:
        delete_project(proj["id"])
        shutil.rmtree(pdir, ignore_errors=True)
        raise

    update_project(proj["id"], media_path=str(dest), duration=info["duration"], is_video=int(info["has_video"]))
    background_tasks.add_task(run_analyze_pipeline, proj["id"], dg_key)
    return {"project": _serialize_project(get_project(proj["id"]))}  # type: ignore[arg-type]


@app.post("/api/projects/{project_id}/retry")
async def api_retry_project(
    project_id: str,
    req: RetryRequest,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")

    if proj.get("error_code") in ("invalid_fish_key", "tts_error") or proj.get("stage") == "synthesizing":
        fish_key = (req.fish_api_key or _env_fish_key()).strip()
        if not proj.get("is_demo") and not fish_key:
            raise HTTPException(status_code=400, detail="Enter your Fish Audio API key before retrying voiceover generation.")
        background_tasks.add_task(run_synthesize_pipeline, project_id, fish_key, False)
    else:
        dg_key = (req.deepgram_api_key or os.getenv("DEEPGRAM_API_KEY") or "").strip()
        if not dg_key:
            raise HTTPException(status_code=400, detail="Enter your Deepgram API key before retrying.")
        background_tasks.add_task(
            run_analyze_pipeline,
            project_id,
            dg_key,
            req.proxy_url.strip() if req.proxy_url else None,
            req.always_use_proxy,
            None,
        )
    return {"retrying": True}


class SpeakerCreateRequest(BaseModel):
    label: str = "New Speaker"
    voice_mode: str = "stock"


@app.post("/api/projects/{project_id}/speakers")
def api_create_speaker(project_id: str, req: SpeakerCreateRequest) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    existing = get_speakers(project_id)
    idx = (max((s["speaker_index"] for s in existing), default=-1) + 1)
    palette = ["#6366f1", "#10b981", "#f59e0b", "#ec4899", "#06b6d4", "#8b5cf6", "#f97316"]
    import uuid as _uuid
    sid = f"spk_{project_id[-6:]}_{_uuid.uuid4().hex[:4]}"
    default_stock = CURATED_STOCK_VOICES[idx % len(CURATED_STOCK_VOICES)]
    from db import get_conn
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO speakers (
                id, project_id, speaker_index, label, color, voice_mode,
                stock_voice_id, stock_voice_name, utterance_count, speaking_seconds
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0.0)
            """,
            (
                sid,
                project_id,
                idx,
                req.label.strip() or f"Speaker {idx + 1}",
                palette[idx % len(palette)],
                "stock" if req.voice_mode != "clone" else "clone",
                default_stock["id"],
                default_stock["name"],
            ),
        )
    return api_get_project(project_id)


class BulkVoiceModeRequest(BaseModel):
    voice_mode: str
    include_background: bool = False


@app.post("/api/projects/{project_id}/speakers/bulk-mode")
def api_bulk_speaker_voice_mode(project_id: str, req: BulkVoiceModeRequest) -> dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        set_project_speakers_voice_mode(project_id, req.voice_mode, req.include_background)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return api_get_project(project_id)


@app.post("/api/projects/{project_id}/speakers/consolidate")
def api_consolidate_speakers(project_id: str, max_main: int = 5) -> dict[str, Any]:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    consolidate_project_speakers(project_id, max_main=max(1, min(10, max_main)))
    return api_get_project(project_id)


@app.patch("/api/projects/{project_id}/speakers/{speaker_id}")
def api_update_speaker(project_id: str, speaker_id: str, req: SpeakerUpdateRequest) -> dict[str, Any]:
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    if "voice_mode" in fields and fields["voice_mode"] not in ("clone", "stock"):
        raise HTTPException(status_code=400, detail="voice_mode must be 'clone' or 'stock'")
    updated = update_speaker(speaker_id, **fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Speaker not found")
    return updated


@app.post("/api/projects/{project_id}/speakers/merge")
def api_merge_speakers(project_id: str, req: SpeakerMergeRequest) -> dict[str, Any]:
    if req.source_speaker_id == req.target_speaker_id:
        raise HTTPException(status_code=400, detail="Cannot merge a speaker into itself")
    merge_speakers(project_id, req.source_speaker_id, req.target_speaker_id)
    return api_get_project(project_id)


@app.post("/api/projects/{project_id}/speakers/undo-merge")
def api_undo_merge(project_id: str) -> dict[str, Any]:
    if not undo_last_merge(project_id):
        raise HTTPException(status_code=400, detail="No speaker merge to undo.")
    return api_get_project(project_id)


@app.patch("/api/projects/{project_id}/utterances/{utterance_id}")
def api_update_utterance(project_id: str, utterance_id: str, req: UtteranceUpdateRequest) -> dict[str, Any]:
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    if fields:
        fields["tts_status"] = "pending"
    updated = update_utterance(utterance_id, **fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Utterance not found")
    return updated


@app.post("/api/projects/{project_id}/synthesize")
async def api_synthesize(
    project_id: str,
    req: SynthesizeRequest,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    fish_key = (req.fish_api_key or _env_fish_key()).strip()
    if not proj.get("is_demo") and not fish_key:
        raise HTTPException(
            status_code=400,
            detail="Fish Audio API key is required (uses s2.1-pro-free model).",
        )
    start_sec = (
        None if req.start_from_seconds is None else max(0.0, float(req.start_from_seconds))
    )
    if start_sec is not None:
        update_project(project_id, start_from_seconds=start_sec)
    background_tasks.add_task(
        run_synthesize_pipeline,
        project_id,
        fish_key or None,
        req.force_regenerate,
        start_sec,
    )
    return {"started": True, "model": "demo-local" if (proj.get("is_demo") and not fish_key) else FISH_FREE_MODEL}


@app.post("/api/projects/{project_id}/export")
async def api_export(project_id: str, req: ExportRequest) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    if not proj.get("voiceover_path") or not Path(proj["voiceover_path"]).exists():
        raise HTTPException(status_code=400, detail="Generate the voiceover track before exporting.")
    pdir = project_dir(project_id)
    is_video = bool(proj["is_video"])
    out_file = pdir / ("dubbed_export.mp4" if is_video else "dubbed_export.mp3")
    await asyncio.to_thread(
        export_dubbed_media,
        Path(proj["media_path"]),
        Path(proj["original_audio_path"]),
        Path(proj["voiceover_path"]),
        out_file,
        is_video,
        req.original_volume,
        req.voiceover_volume,
        req.auto_duck,
    )
    update_project(project_id, export_path=str(out_file))
    return {"export_url": f"/api/projects/{project_id}/media/export", "filename": out_file.name}


class DefaultVoiceRequest(BaseModel):
    voice_id: str
    voice_name: str
    voice_mode: str = "stock"
    sample_url: str | None = None
    ref_audio_path: str | None = None
    ref_text: str | None = None


class SaveSpeakerPresetRequest(BaseModel):
    project_id: str
    speaker_id: str
    name: str
    also_set_default_slot: int | None = None


@app.get("/api/voices/defaults")
def api_get_voice_defaults() -> dict[str, Any]:
    return {
        "defaults": get_default_voices(),
        "saved_voices": list_saved_voices(),
    }


@app.put("/api/voices/defaults/{slot_index}")
def api_set_voice_default(slot_index: int, req: DefaultVoiceRequest) -> dict[str, Any]:
    if slot_index < 0 or slot_index > 15:
        raise HTTPException(status_code=400, detail="Speaker slot must be between 0 and 15.")
    saved = set_default_voice(
        slot_index=slot_index,
        voice_id=req.voice_id,
        voice_name=req.voice_name,
        voice_mode=req.voice_mode,
        sample_url=req.sample_url,
        ref_audio_path=req.ref_audio_path,
        ref_text=req.ref_text,
    )
    return {"default": saved, "defaults": get_default_voices()}


@app.post("/api/voices/saved")
def api_save_speaker_voice_preset(req: SaveSpeakerPresetRequest) -> dict[str, Any]:
    speakers = get_speakers(req.project_id)
    sp = next((s for s in speakers if s["id"] == req.speaker_id), None)
    if not sp:
        raise HTTPException(status_code=404, detail="Speaker not found")
    presets_dir = DATA_DIR / "saved_voices"
    presets_dir.mkdir(parents=True, exist_ok=True)
    ref_copy: str | None = None
    ref_text: str | None = None
    voice_id: str | None = sp.get("stock_voice_id")
    mode = sp.get("voice_mode", "stock")
    if mode == "clone" and sp.get("ref_audio_path") and Path(sp["ref_audio_path"]).exists():
        dst = presets_dir / f"{req.speaker_id}_ref.wav"
        shutil.copy2(sp["ref_audio_path"], dst)
        ref_copy = str(dst)
        ref_text = sp.get("ref_text")
        voice_id = None
    preset = save_voice_preset(
        name=req.name.strip() or sp["label"],
        voice_mode="stock",
        voice_id=voice_id,
        ref_audio_path=ref_copy,
        ref_text=ref_text,
    )
    if req.also_set_default_slot is not None:
        set_default_voice(
            slot_index=req.also_set_default_slot,
            voice_id=preset["id"],
            voice_name=preset["name"],
            voice_mode="stock",
            ref_audio_path=ref_copy,
            ref_text=ref_text,
        )
    return {"saved_voice": preset, "saved_voices": list_saved_voices(), "defaults": get_default_voices()}


@app.get("/api/voices/fish-search")
async def api_search_fish_voices(
    q: str = Query("podcast"),
    language: str = Query("en"),
    fish_api_key: str = Query(""),
) -> dict[str, Any]:
    key = (fish_api_key or _env_fish_key()).strip()
    if not key:
        return {"voices": CURATED_STOCK_VOICES, "live": False}
    try:
        voices = await search_fish_stock_voices(key, query=q, language=language, page_size=12)
        return {"voices": voices, "live": True}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=re.sub(r"/(?:home|tmp)/[^\s]+", "", str(exc)))


@app.get("/api/voices/fish-lookup")
async def api_lookup_fish_voice(
    input: str = Query(""),
    fish_api_key: str = Query(""),
) -> dict[str, Any]:
    key = (fish_api_key or _env_fish_key()).strip()
    if not key:
        raise HTTPException(status_code=400, detail="Add your Fish Audio API key in API Keys & Geo-Proxy to look up Fish voices.")
    try:
        voice = await fetch_fish_voice_by_id(key, input)
        return {"voice": voice}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=re.sub(r"/(?:home|tmp)/[^\s]+", "", str(exc)))


@app.get("/api/voices/preview")
async def api_preview_voice(
    voice_id: str = Query(""),
    fish_api_key: str = Query(""),
) -> FileResponse:
    """Return a cached MP3 preview for any Fish voice, curated voice, or saved preset."""
    key = (fish_api_key or _env_fish_key()).strip()
    previews_dir = DATA_DIR / "voice_previews"
    previews_dir.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", voice_id or "default")[:64]
    cached = previews_dir / f"{safe_id}.mp3"
    if cached.exists() and cached.stat().st_size > 1000:
        return FileResponse(cached, media_type="audio/mpeg")

    if not key:
        raise HTTPException(status_code=400, detail="Add your Fish Audio API key to preview Fish Audio voices.")

    try:
        if voice_id.startswith("saved_"):
            preset = get_saved_voice(voice_id)
            if not preset:
                raise HTTPException(status_code=404, detail="Saved voice not found")
            if preset.get("ref_audio_path") and Path(preset["ref_audio_path"]).exists():
                await synthesize_fish_tts(
                    api_key=key,
                    text="Hi, this is a quick preview of how this voice sounds for your English voiceover.",
                    output_path=cached,
                    reference_audio_path=Path(preset["ref_audio_path"]),
                    reference_text=preset.get("ref_text"),
                )
                return FileResponse(cached, media_type="audio/mpeg")
            resolved = preset.get("voice_id")
        else:
            resolved = await resolve_stock_voice_id(key, voice_id)

        # Prefer Fish's pre-recorded sample MP3 if available
        if resolved:
            try:
                info = await fetch_fish_voice_by_id(key, resolved)
                if info.get("sample_url"):
                    import httpx as _httpx

                    async with _httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                        sr = await client.get(info["sample_url"])
                        if sr.status_code == 200 and len(sr.content) > 1000:
                            cached.write_bytes(sr.content)
                            return FileResponse(cached, media_type="audio/mpeg")
            except Exception:
                pass

        await synthesize_fish_tts(
            api_key=key,
            text="Hi, this is a quick preview of how this voice sounds for your English voiceover.",
            output_path=cached,
            reference_id=resolved,
        )
        return FileResponse(cached, media_type="audio/mpeg")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=re.sub(r"/(?:home|tmp)/[^\s]+", "", str(exc)))


@app.get("/api/projects/{project_id}/speakers/{speaker_id}/reference")
def api_speaker_ref_audio(project_id: str, speaker_id: str) -> FileResponse:
    speakers = get_speakers(project_id)
    sp = next((s for s in speakers if s["id"] == speaker_id), None)
    if not sp or not sp.get("ref_audio_path") or not Path(sp["ref_audio_path"]).exists():
        raise HTTPException(status_code=404, detail="Reference clip not found")
    return FileResponse(sp["ref_audio_path"], media_type="audio/wav")


@app.get("/api/projects/{project_id}/media/{kind}")
def api_serve_media(project_id: str, kind: str) -> FileResponse:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    mapping = {
        "video": (proj.get("media_path"), "video/mp4"),
        "original": (proj.get("original_audio_path"), "audio/mpeg"),
        "voiceover": (proj.get("voiceover_path"), "audio/mpeg"),
        "export": (proj.get("export_path"), "video/mp4" if proj.get("is_video") else "audio/mpeg"),
    }
    if kind not in mapping:
        raise HTTPException(status_code=400, detail="Invalid media kind")
    path_str, mime = mapping[kind]
    if not path_str or not Path(path_str).exists():
        raise HTTPException(status_code=404, detail="Media file not found")
    filename = Path(path_str).name if kind == "export" else None
    return FileResponse(path_str, media_type=mime, filename=filename)


FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> FileResponse:
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
