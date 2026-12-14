from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Any

from audio_utils import (
    build_voiceover_track,
    extract_clean_reference_clip,
    extract_playback_audio,
    extract_stt_audio,
    fit_clip_to_window,
    pick_best_reference_segment,
    probe_media,
)
from db import (
    get_default_voices,
    get_project,
    get_saved_voice,
    get_speakers,
    get_utterances,
    project_dir,
    replace_utterances,
    update_project,
    update_utterance,
    upsert_speakers,
)
from ingest import BotChallengeError, GeoRestrictionError, download_from_url
from providers import (
    CURATED_STOCK_VOICES,
    InvalidDeepgramKeyError,
    InvalidFishKeyError,
    merge_fragmented_utterances,
    resolve_stock_voice_details,
    resolve_stock_voice_id,
    synthesize_fish_tts,
    transcribe_deepgram,
    translate_texts_free,
    validate_deepgram_key,
    validate_fish_key,
)

MAX_DURATION_SECONDS = 4 * 3600  # 4 hours
MAX_MAIN_SPEAKERS = 5
_ACTIVE_JOBS: set[str] = set()


def is_project_running(project_id: str) -> bool:
    return project_id in _ACTIVE_JOBS

SPEAKER_COLORS = [
    "#6366f1",  # indigo
    "#10b981",  # emerald
    "#f59e0b",  # amber
    "#ec4899",  # pink
    "#06b6d4",  # cyan
    "#8b5cf6",  # violet
    "#f97316",  # orange
]


def _sanitize_error(msg: str) -> str:
    """Strip any local filesystem paths or raw JSON blobs before surfacing errors to users."""
    cleaned = re.sub(r"/(?:home|tmp|var|Users|opt)/[^\s:'\"]+", "[local file]", msg)
    if len(cleaned) > 280:
        cleaned = cleaned[:277] + "..."
    return cleaned


async def run_analyze_pipeline(
    project_id: str,
    deepgram_api_key: str,
    proxy_url: str | None = None,
    always_use_proxy: bool = False,
    cookies_path: Path | None = None,
) -> None:
    proj = get_project(project_id)
    if not proj:
        return
    if project_id in _ACTIVE_JOBS:
        return
    _ACTIVE_JOBS.add(project_id)
    pdir = project_dir(project_id)

    try:
        # 0. Validate Deepgram key BEFORE downloading any video so bad keys fail immediately
        update_project(project_id, status="processing", stage="verifying_key", progress=0.04, error=None, error_code=None)
        ok, msg = await validate_deepgram_key(deepgram_api_key)
        if not ok:
            raise InvalidDeepgramKeyError(msg)

        # 1. Ingest URL if needed
        media_path = Path(proj["media_path"]) if proj.get("media_path") else None
        if proj["source_type"] == "url" and (not media_path or not media_path.exists()):
            update_project(project_id, stage="downloading", progress=0.10)
            res = await asyncio.to_thread(
                download_from_url,
                proj["source_url"],
                pdir,
                proxy_url,
                always_use_proxy,
                cookies_path,
            )
            media_path = res.media_path
            update_project(
                project_id,
                title=res.title or proj["title"],
                media_path=str(media_path),
                proxy_used=int(res.proxy_used),
                progress=0.24,
            )

        if not media_path or not media_path.exists():
            raise RuntimeError("Source media file is missing. Please re-upload or retry the download.")

        # 2. Probe media & enforce 4-hour duration limit
        update_project(project_id, stage="extracting_audio", progress=0.28)
        info = await asyncio.to_thread(probe_media, media_path)
        if not info.get("has_audio"):
            raise ValueError("This video has no audio track to transcribe.")
        if info["duration"] <= 0.2:
            raise ValueError("This file does not contain a readable audio or video track.")
        if info["duration"] > MAX_DURATION_SECONDS:
            hrs = info["duration"] / 3600.0
            raise ValueError(
                f"This media is {hrs:.1f} hours long, which exceeds the 4-hour limit. Please trim it to 4 hours or less."
            )

        orig_audio = pdir / "original_audio.mp3"
        stt_audio = pdir / "stt_audio.mp3"
        if not orig_audio.exists():
            await asyncio.to_thread(extract_playback_audio, media_path, orig_audio)
        if not stt_audio.exists():
            await asyncio.to_thread(extract_stt_audio, media_path, stt_audio)
        update_project(
            project_id,
            duration=info["duration"],
            is_video=int(info["has_video"]),
            original_audio_path=str(orig_audio),
            stt_audio_path=str(stt_audio),
            progress=0.40,
        )

        # 3. Transcribe + Diarize with Deepgram Nova-3 (cached on disk so retries never re-bill)
        dg_cache = pdir / "deepgram_cache.json"
        if dg_cache.exists():
            cached = json.loads(dg_cache.read_text(encoding="utf-8"))
            raw_utts = cached.get("utterances") or []
            detected_lang = cached.get("detected_lang")
            update_project(project_id, stage="transcribing", progress=0.62)
        else:
            update_project(project_id, stage="transcribing", progress=0.48)
            raw_utts, detected_lang = await transcribe_deepgram(
                stt_audio, deepgram_api_key, source_lang=proj["source_lang"]
            )
            if raw_utts:
                dg_cache.write_text(
                    json.dumps({"utterances": raw_utts, "detected_lang": detected_lang}),
                    encoding="utf-8",
                )
        if not raw_utts:
            raise RuntimeError("No speech was detected in this audio. Verify the file has spoken dialogue and matches the selected language.")

        lang_warn: str | None = None
        if detected_lang and proj["source_lang"] != "auto":
            expected_base = proj["source_lang"].split("-")[0].lower()
            detected_base = detected_lang.split("-")[0].lower()
            if expected_base != detected_base:
                lang_warn = (
                    f"Heads up: the audio looked closer to '{detected_lang}' than '{proj['source_lang']}'. "
                    "If the transcript looks off, try switching Source Language to Auto-detect."
                )

        # 4. Build speaker records & extract clean reference clips
        # Rank speakers by total talk time; keep top 5 distinct and group the rest into "Other Speakers".
        update_project(project_id, stage="extracting_voice_samples", progress=0.68)
        raw_utts = merge_fragmented_utterances(raw_utts)
        raw_talk: dict[int, float] = {}
        for u in raw_utts:
            raw_talk[u["speaker"]] = raw_talk.get(u["speaker"], 0.0) + max(0.0, float(u["end"]) - float(u["start"]))
        ranked_spks = sorted(raw_talk.keys(), key=lambda s: (-raw_talk[s], s))
        main_spks = ranked_spks[:MAX_MAIN_SPEAKERS]
        other_spks = set(ranked_spks[MAX_MAIN_SPEAKERS:])

        saved_defaults = {d["slot_index"]: d for d in get_default_voices()}
        spk_map: dict[int, str] = {}
        speaker_records: list[dict[str, Any]] = []
        for idx, raw_spk in enumerate(main_spks):
            sid = f"spk_{project_id[-6:]}_{raw_spk}"
            spk_map[raw_spk] = sid
            slot_default = saved_defaults.get(idx)
            default_stock = CURATED_STOCK_VOICES[idx % len(CURATED_STOCK_VOICES)]
            speaker_records.append(
                {
                    "id": sid,
                    "speaker_index": idx,
                    "label": f"Speaker {idx + 1}",
                    "color": SPEAKER_COLORS[idx % len(SPEAKER_COLORS)],
                    "voice_mode": slot_default["voice_mode"] if slot_default else "stock",
                    "stock_voice_id": slot_default["voice_id"] if slot_default else default_stock["id"],
                    "stock_voice_name": slot_default["voice_name"] if slot_default else default_stock["name"],
                    "utterance_count": 0,
                    "speaking_seconds": 0.0,
                }
            )

        if other_spks:
            other_sid = f"spk_{project_id[-6:]}_other"
            for raw_spk in other_spks:
                spk_map[raw_spk] = other_sid
            bg_stock = CURATED_STOCK_VOICES[0]
            speaker_records.append(
                {
                    "id": other_sid,
                    "speaker_index": len(main_spks),
                    "label": f"Other Speakers ({len(other_spks)} grouped)",
                    "color": "#64748b",
                    "voice_mode": "stock",
                    "stock_voice_id": bg_stock["id"],
                    "stock_voice_name": bg_stock["name"],
                    "utterance_count": 0,
                    "speaking_seconds": 0.0,
                }
            )

        utterance_records: list[dict[str, Any]] = []
        spk_stats: dict[str, list[float]] = {s["id"]: [0, 0.0] for s in speaker_records}
        for seq, u in enumerate(raw_utts):
            sid = spk_map[u["speaker"]]
            dur = max(0.0, u["end"] - u["start"])
            spk_stats[sid][0] += 1
            spk_stats[sid][1] += dur
            utterance_records.append(
                {
                    "id": f"utt_{uuid.uuid4().hex[:10]}",
                    "seq": seq,
                    "speaker_id": sid,
                    "start_time": u["start"],
                    "end_time": u["end"],
                    "source_text": u["text"],
                    "translated_text": "",
                    "tts_status": "pending",
                }
            )

        refs_dir = pdir / "refs"
        refs_dir.mkdir(exist_ok=True)
        for sp in speaker_records:
            sid = sp["id"]
            sp["utterance_count"] = int(spk_stats[sid][0])
            sp["speaking_seconds"] = round(spk_stats[sid][1], 1)
            seg = pick_best_reference_segment(utterance_records, sid)
            if seg:
                r_start, r_end, r_text = seg
                ref_wav = refs_dir / f"{sid}.wav"
                ref_dur = await asyncio.to_thread(extract_clean_reference_clip, orig_audio, r_start, r_end, ref_wav)
                sp["ref_audio_path"] = str(ref_wav)
                sp["ref_text"] = r_text
                sp["ref_start"] = r_start
                sp["ref_end"] = r_end
                sp["ref_duration"] = round(ref_dur, 1)

        # Save speakers & source utterances immediately so Speakers appear before translation finishes
        upsert_speakers(project_id, speaker_records)
        replace_utterances(project_id, utterance_records)

        # 5. Free Portuguese -> English translation (local offline Argos for long videos, live progress)
        update_project(project_id, stage="translating", progress=0.82)

        def _on_translate_progress(done: int, total: int) -> None:
            pct = 0.82 + 0.16 * (done / max(1, total))
            update_project(project_id, stage="translating", progress=round(min(0.98, pct), 3))

        translated = await asyncio.to_thread(
            translate_texts_free,
            [u["source_text"] for u in utterance_records],
            proj["source_lang"],
            proj["target_lang"],
            _on_translate_progress,
        )
        for u, en_text in zip(utterance_records, translated):
            u["translated_text"] = en_text

        replace_utterances(project_id, utterance_records)
        update_project(
            project_id,
            status="ready_for_review",
            stage="ready_for_review",
            progress=1.0,
            error=None,
            error_code=None,
            language_warning=lang_warn,
        )

    except InvalidDeepgramKeyError as exc:
        update_project(
            project_id,
            status="failed",
            stage="verifying_key",
            error=str(exc),
            error_code="invalid_deepgram_key",
        )
    except GeoRestrictionError:
        update_project(
            project_id,
            status="failed",
            stage="downloading",
            error=(
                "This YouTube video is blocked in this server's country. "
                "Add a SOCKS5/HTTP proxy URL in API Keys & Geo-Proxy and click Retry, or upload the file directly."
            ),
            error_code="geo_blocked",
        )
    except BotChallengeError:
        update_project(
            project_id,
            status="failed",
            stage="downloading",
            error=(
                "YouTube asked for bot verification or sign-in on this IP. "
                "Upload the video/audio file locally instead, or retry with a residential proxy."
            ),
            error_code="bot_or_auth",
        )
    except ValueError as exc:
        update_project(
            project_id,
            status="failed",
            stage="extracting_audio",
            error=str(exc),
            error_code="invalid_media",
        )
    except Exception as exc:
        update_project(
            project_id,
            status="failed",
            stage="error",
            error=_sanitize_error(str(exc)),
            error_code="pipeline_error",
        )
    finally:
        _ACTIVE_JOBS.discard(project_id)


async def run_synthesize_pipeline(
    project_id: str,
    fish_api_key: str | None = None,
    force_regenerate: bool = False,
    start_from_seconds: float | None = None,
) -> None:
    from demo import synthesize_demo_speech

    proj = get_project(project_id)
    if not proj:
        return
    if project_id in _ACTIVE_JOBS:
        return
    _ACTIVE_JOBS.add(project_id)
    pdir = project_dir(project_id)
    clips_dir = pdir / "clips"
    clips_dir.mkdir(exist_ok=True)
    is_demo_local = bool(proj.get("is_demo")) and not (fish_api_key or "").strip()

    try:
        update_project(project_id, status="synthesizing", stage="preparing_voices", progress=0.05, error=None, error_code=None)
        speakers = {s["id"]: s for s in get_speakers(project_id)}
        utterances = get_utterances(project_id)
        if not utterances:
            raise RuntimeError("No utterances to synthesize.")

        if not is_demo_local:
            ok, msg = await validate_fish_key(fish_api_key or "")
            if not ok:
                raise InvalidFishKeyError(msg)

        resolved_stock: dict[str, str | None] = {}
        resolved_saved_presets: dict[str, dict[str, Any]] = {}
        if not is_demo_local and fish_api_key:
            for sid, sp in speakers.items():
                if sp["voice_mode"] == "stock":
                    sv_id = sp.get("stock_voice_id") or ""
                    if sv_id.startswith("saved_"):
                        preset = get_saved_voice(sv_id)
                        if preset:
                            resolved_saved_presets[sid] = preset
                            continue
                    resolved_id, resolved_name = await resolve_stock_voice_details(fish_api_key, sv_id)
                    resolved_stock[sid] = resolved_id
                    # Lock auto-pick ("search:...") to the concrete Fish voice ID on first resolution
                    # so future renders never silently swap the speaker to a different voice.
                    if sv_id.startswith("search:") and resolved_id:
                        with get_conn() as conn:
                            conn.execute(
                                "UPDATE speakers SET stock_voice_id = ?, stock_voice_name = ? WHERE id = ? AND project_id = ?",
                                (resolved_id, resolved_name or resolved_id, sid, project_id),
                            )
                        sp["stock_voice_id"] = resolved_id
                        sp["stock_voice_name"] = resolved_name or resolved_id

        effective_start = (
            float(proj.get("start_from_seconds") or 0.0)
            if start_from_seconds is None
            else float(start_from_seconds)
        )
        start_sec = max(0.0, effective_start)
        update_project(project_id, start_from_seconds=start_sec)
        if start_sec > 0.0:
            for u in utterances:
                if float(u["end_time"]) < start_sec:
                    update_utterance(u["id"], tts_status="skipped", tts_audio_path=None, error=None)
        target_pairs = [
            (i, u) for i, u in enumerate(utterances) if float(u["end_time"]) >= start_sec
        ]

        sem = asyncio.Semaphore(4)
        total = len(target_pairs)
        completed = 0

        async def synth_one(idx: int, u: dict[str, Any]) -> None:
            nonlocal completed
            fitted_path = clips_dir / f"{u['seq']:05d}_{u['id']}.mp3"
            if (
                not force_regenerate
                and u["tts_status"] == "done"
                and u.get("tts_audio_path")
                and Path(u["tts_audio_path"]).exists()
            ):
                completed += 1
                return

            text = (u.get("translated_text") or u.get("source_text") or "").strip()
            if not text:
                completed += 1
                return

            sp = speakers[u["speaker_id"]]
            raw_path = clips_dir / f"raw_{u['seq']:05d}_{u['id']}.mp3"

            async with sem:
                if is_demo_local:
                    await asyncio.to_thread(
                        synthesize_demo_speech,
                        text,
                        "en",
                        int(sp["speaker_index"]),
                        raw_path,
                        sp["voice_mode"],
                    )
                elif sp["voice_mode"] == "clone" and sp.get("ref_audio_path") and Path(sp["ref_audio_path"]).exists():
                    await synthesize_fish_tts(
                        api_key=fish_api_key or "",
                        text=text,
                        output_path=raw_path,
                        reference_audio_path=Path(sp["ref_audio_path"]),
                        reference_text=sp.get("ref_text"),
                    )
                elif sp["id"] in resolved_saved_presets:
                    preset = resolved_saved_presets[sp["id"]]
                    if preset.get("ref_audio_path") and Path(preset["ref_audio_path"]).exists():
                        await synthesize_fish_tts(
                            api_key=fish_api_key or "",
                            text=text,
                            output_path=raw_path,
                            reference_audio_path=Path(preset["ref_audio_path"]),
                            reference_text=preset.get("ref_text"),
                        )
                    else:
                        await synthesize_fish_tts(
                            api_key=fish_api_key or "",
                            text=text,
                            output_path=raw_path,
                            reference_id=preset.get("voice_id"),
                        )
                else:
                    await synthesize_fish_tts(
                        api_key=fish_api_key or "",
                        text=text,
                        output_path=raw_path,
                        reference_id=resolved_stock.get(sp["id"]),
                    )

            next_start = utterances[idx + 1]["start_time"] if idx + 1 < len(utterances) else proj["duration"]
            available_window = max(0.5, float(next_start) - float(u["start_time"]) - 0.08)
            new_dur, speed_ratio = await asyncio.to_thread(fit_clip_to_window, raw_path, available_window, fitted_path)
            raw_path.unlink(missing_ok=True)

            update_utterance(
                u["id"],
                tts_status="done",
                tts_audio_path=str(fitted_path),
                tts_duration=round(new_dur, 2),
                speed_ratio=round(speed_ratio, 3),
                error=None,
            )
            completed += 1
            if completed % 2 == 0 or completed == total:
                update_project(
                    project_id,
                    stage=f"synthesizing ({completed}/{total})",
                    progress=0.10 + 0.75 * (completed / max(1, total)),
                )

        await asyncio.gather(*(synth_one(i, u) for i, u in target_pairs))

        update_project(project_id, stage="mixing_audio", progress=0.90)
        fresh_utts = get_utterances(project_id)
        vo_path = pdir / "voiceover_track.mp3"
        await asyncio.to_thread(
            build_voiceover_track,
            fresh_utts,
            float(proj["duration"] or 10.0),
            vo_path,
            pdir,
        )
        update_project(
            project_id,
            status="completed",
            stage="completed",
            progress=1.0,
            voiceover_path=str(vo_path),
            error=None,
            error_code=None,
        )
    except InvalidFishKeyError as exc:
        update_project(
            project_id,
            status="failed",
            stage="preparing_voices",
            error=str(exc),
            error_code="invalid_fish_key",
        )
    except Exception as exc:
        update_project(
            project_id,
            status="failed",
            stage="synthesizing",
            error=_sanitize_error(str(exc)),
            error_code="tts_error",
        )
    finally:
        _ACTIVE_JOBS.discard(project_id)


def consolidate_project_speakers(project_id: str, max_main: int = MAX_MAIN_SPEAKERS) -> dict[str, Any]:
    """Keep top `max_main` speakers by talk time distinct and group the rest into one 'Other Speakers' voice."""
    from db import get_conn

    proj = get_project(project_id)
    if not proj:
        raise ValueError("Project not found")
    speakers = get_speakers(project_id)
    utts = get_utterances(project_id)
    if len(speakers) <= max_main:
        return {"kept": len(speakers), "grouped": 0}

    ranked = sorted(
        speakers,
        key=lambda s: (s["id"].endswith("_other"), -float(s.get("speaking_seconds") or 0.0), s["speaker_index"]),
    )
    main = [s for s in ranked if not s["id"].endswith("_other")][:max_main]
    main_ids = {s["id"] for s in main}
    minor = [s for s in speakers if s["id"] not in main_ids]
    if not minor:
        return {"kept": len(main), "grouped": 0}

    saved_defaults = {d["slot_index"]: d for d in get_default_voices()}
    other_sid = f"spk_{project_id[-6:]}_other"
    bg_stock = CURATED_STOCK_VOICES[0]

    minor_ids = {s["id"] for s in minor}
    minor_utts = [u for u in utts if u["speaker_id"] in minor_ids]
    other_sec = round(sum(max(0.0, float(u["end_time"]) - float(u["start_time"])) for u in minor_utts), 1)
    other_cnt = len(minor_utts)

    new_speakers: list[dict[str, Any]] = []
    for idx, sp in enumerate(main):
        slot_default = saved_defaults.get(idx)
        default_stock = CURATED_STOCK_VOICES[idx % len(CURATED_STOCK_VOICES)]
        existing_voice_id = sp.get("stock_voice_id")
        existing_voice_name = sp.get("stock_voice_name")
        has_explicit_voice = bool(existing_voice_id) and not str(existing_voice_id).startswith("search:")
        new_speakers.append(
            {
                "id": sp["id"],
                "speaker_index": idx,
                "label": f"Speaker {idx + 1}",
                "color": SPEAKER_COLORS[idx % len(SPEAKER_COLORS)],
                "voice_mode": sp.get("voice_mode") or (slot_default["voice_mode"] if slot_default else "stock"),
                "stock_voice_id": (
                    existing_voice_id
                    if has_explicit_voice
                    else (slot_default["voice_id"] if slot_default else default_stock["id"])
                ),
                "stock_voice_name": (
                    existing_voice_name
                    if has_explicit_voice
                    else (slot_default["voice_name"] if slot_default else default_stock["name"])
                ),
                "ref_audio_path": sp.get("ref_audio_path"),
                "ref_text": sp.get("ref_text"),
                "ref_start": sp.get("ref_start"),
                "ref_end": sp.get("ref_end"),
                "ref_duration": sp.get("ref_duration"),
                "utterance_count": sp.get("utterance_count", 0),
                "speaking_seconds": sp.get("speaking_seconds", 0.0),
            }
        )

    new_speakers.append(
        {
            "id": other_sid,
            "speaker_index": len(main),
            "label": f"Other Speakers ({len(minor)} grouped)",
            "color": "#64748b",
            "voice_mode": "stock",
            "stock_voice_id": bg_stock["id"],
            "stock_voice_name": bg_stock["name"],
            "ref_audio_path": None,
            "ref_text": None,
            "ref_start": None,
            "ref_end": None,
            "ref_duration": None,
            "utterance_count": other_cnt,
            "speaking_seconds": other_sec,
        }
    )

    with get_conn() as conn:
        # 1. Ensure the grouped "Other Speakers" row exists first (FK safety)
        other_sp = new_speakers[-1]
        conn.execute(
            """
            INSERT OR REPLACE INTO speakers (
                id, project_id, speaker_index, label, color, voice_mode,
                stock_voice_id, stock_voice_name, ref_audio_path, ref_text,
                ref_start, ref_end, ref_duration, utterance_count, speaking_seconds
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                other_sp["id"],
                project_id,
                other_sp["speaker_index"],
                other_sp["label"],
                other_sp["color"],
                other_sp["voice_mode"],
                other_sp["stock_voice_id"],
                other_sp["stock_voice_name"],
                None,
                None,
                None,
                None,
                None,
                other_sp["utterance_count"],
                other_sp["speaking_seconds"],
            ),
        )
        # 2. Reassign minor speakers' utterances to Other Speakers
        for mid in minor_ids:
            if mid != other_sid:
                conn.execute(
                    "UPDATE utterances SET speaker_id = ?, tts_status = 'pending', tts_audio_path = NULL WHERE project_id = ? AND speaker_id = ?",
                    (other_sid, project_id, mid),
                )
        # 3. Delete old minor speaker rows now that no utterances reference them
        for mid in minor_ids:
            if mid != other_sid:
                conn.execute("DELETE FROM speakers WHERE id = ? AND project_id = ?", (mid, project_id))
        # 4. Update the top main speakers' rank, label, color, and default voices
        for sp in new_speakers[:-1]:
            conn.execute(
                """
                UPDATE speakers
                SET speaker_index = ?, label = ?, color = ?, voice_mode = ?,
                    stock_voice_id = ?, stock_voice_name = ?
                WHERE id = ? AND project_id = ?
                """,
                (
                    sp["speaker_index"],
                    sp["label"],
                    sp["color"],
                    sp["voice_mode"],
                    sp["stock_voice_id"],
                    sp["stock_voice_name"],
                    sp["id"],
                    project_id,
                ),
            )
    if proj.get("voiceover_path"):
        update_project(project_id, mix_stale=1)
    return {"kept": len(main), "grouped": len(minor)}


def set_project_speakers_voice_mode(
    project_id: str,
    voice_mode: str,
    include_background: bool = False,
) -> int:
    """Bulk-switch all main speakers to 'clone' (own voice) or 'stock' (Fish library) in one click."""
    from db import get_conn

    proj = get_project(project_id)
    if not proj:
        raise ValueError("Project not found")
    if voice_mode not in ("clone", "stock"):
        raise ValueError("voice_mode must be 'clone' or 'stock'")

    speakers = get_speakers(project_id)
    updated_ids: list[str] = []
    with get_conn() as conn:
        for sp in speakers:
            is_bg = sp["id"].endswith("_other") or str(sp.get("label") or "").startswith("Other Speakers")
            if voice_mode == "clone":
                if is_bg and not include_background:
                    continue
                if not sp.get("ref_audio_path"):
                    continue
            conn.execute(
                "UPDATE speakers SET voice_mode = ? WHERE id = ? AND project_id = ?",
                (voice_mode, sp["id"], project_id),
            )
            conn.execute(
                "UPDATE utterances SET tts_status = 'pending', tts_audio_path = NULL WHERE project_id = ? AND speaker_id = ?",
                (project_id, sp["id"]),
            )
            updated_ids.append(sp["id"])
    if updated_ids and proj.get("voiceover_path"):
        update_project(project_id, mix_stale=1)
    return len(updated_ids)
