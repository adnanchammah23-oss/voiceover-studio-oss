from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for candidate in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"):
        if Path(candidate).exists():
            return candidate
    raise RuntimeError(
        f"{name} is not installed or not on PATH. On macOS, install it with: brew install ffmpeg"
    )


def run_ffmpeg(args: list[str], timeout: int = 600) -> None:
    cmd = [_find_bin("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg error: {res.stderr.strip() or 'unknown error'}")


def probe_media(path: Path) -> dict[str, Any]:
    cmd = [
        _find_bin("ffprobe"),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe error: {res.stderr.strip()}")
    data = json.loads(res.stdout)
    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    streams = data.get("streams", [])
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return {"duration": duration, "has_video": has_video, "has_audio": has_audio}


def extract_stt_audio(input_path: Path, output_path: Path) -> None:
    """Extract compact 64 kbps 16 kHz mono MP3 so even 4-hour files stay ~115 MB."""
    run_ffmpeg(
        [
            "-i",
            str(input_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "64k",
            str(output_path),
        ],
        timeout=900,
    )


def extract_playback_audio(input_path: Path, output_path: Path) -> None:
    """Extract clean stereo 128 kbps MP3 for synced original-audio playback."""
    run_ffmpeg(
        [
            "-i",
            str(input_path),
            "-vn",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-b:a",
            "128k",
            str(output_path),
        ],
        timeout=900,
    )


def pick_best_reference_segment(
    utterances: list[dict[str, Any]],
    speaker_id: str,
    target_min: float = 12.0,
    target_max: float = 24.0,
) -> tuple[float, float, str] | None:
    """Pick the cleanest, non-overlapping 12-24s speech window for zero-shot cloning."""
    mine = [u for u in utterances if u["speaker_id"] == speaker_id]
    others = [u for u in utterances if u["speaker_id"] != speaker_id]
    if not mine:
        return None

    def has_overlap(start: float, end: float) -> bool:
        for o in others:
            if o["start_time"] < end - 0.15 and o["end_time"] > start + 0.15:
                return True
        return False

    best_score = -1.0
    best_window: tuple[float, float, str] | None = None

    # First try contiguous single-speaker blocks (merged if gap <= 1.2s and no other speaker interrupts)
    blocks: list[list[dict[str, Any]]] = []
    for u in mine:
        if not blocks:
            blocks.append([u])
            continue
        prev = blocks[-1][-1]
        gap = u["start_time"] - prev["end_time"]
        if gap <= 1.2 and not has_overlap(prev["end_time"], u["start_time"]):
            blocks[-1].append(u)
        else:
            blocks.append([u])

    for block in blocks:
        cur_start = block[0]["start_time"]
        cur_end = block[0]["end_time"]
        texts = [block[0]["source_text"].strip()]
        for u in block[1:]:
            if u["end_time"] - cur_start <= target_max:
                cur_end = u["end_time"]
                texts.append(u["source_text"].strip())
            else:
                break
        dur = cur_end - cur_start
        overlap_penalty = 0.2 if has_overlap(cur_start, cur_end) else 1.0
        # Prefer windows close to 15-20s with no overlap
        if target_min <= dur <= target_max:
            length_score = 100.0 - abs(dur - 18.0)
        elif dur < target_min:
            length_score = dur * 5.0
        else:
            length_score = max(10.0, 90.0 - (dur - target_max) * 2.0)
        score = length_score * overlap_penalty
        if score > best_score:
            best_score = score
            end_clamped = min(cur_end, cur_start + target_max)
            best_window = (cur_start, end_clamped, " ".join(texts))

    return best_window


def extract_clean_reference_clip(
    audio_path: Path,
    start: float,
    end: float,
    output_wav: Path,
) -> float:
    """Extract a high-pass filtered, loudness-normalized mono 24 kHz WAV clip for cloning."""
    dur = max(1.0, min(25.0, end - start))
    run_ffmpeg(
        [
            "-ss",
            f"{max(0.0, start):.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-af",
            "highpass=f=80,lowpass=f=11000,loudnorm=I=-16:TP=-1.5:LRA=11",
            str(output_wav),
        ],
        timeout=120,
    )
    return probe_media(output_wav)["duration"]


def fit_clip_to_window(
    clip_path: Path,
    max_duration: float,
    output_path: Path,
    max_speed: float = 1.18,
) -> tuple[float, float]:
    """Gently speed-adjust a synthesized clip (<= 1.18x) if it would collide with the next turn."""
    orig_dur = probe_media(clip_path)["duration"]
    if orig_dur <= 0.05:
        return orig_dur, 1.0
    if max_duration <= 0.25 or orig_dur <= max_duration:
        run_ffmpeg(
            [
                "-i",
                str(clip_path),
                "-ac",
                "1",
                "-ar",
                "44100",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(output_path),
            ]
        )
        return orig_dur, 1.0

    needed_ratio = min(max_speed, max(1.0, orig_dur / max_duration))
    run_ffmpeg(
        [
            "-i",
            str(clip_path),
            "-ac",
            "1",
            "-ar",
            "44100",
            "-af",
            f"atempo={needed_ratio:.4f}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(output_path),
        ]
    )
    new_dur = probe_media(output_path)["duration"]
    return new_dur, needed_ratio


def build_voiceover_track(
    utterances: list[dict[str, Any]],
    total_duration: float,
    output_path: Path,
    work_dir: Path,
    batch_size: int = 35,
) -> Path:
    """Mix all timed utterance clips into one synchronized MP3 track in memory-safe batches."""
    ready = [
        u
        for u in utterances
        if u.get("tts_audio_path") and Path(u["tts_audio_path"]).exists()
    ]
    if not ready:
        run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-t",
                f"{max(1.0, total_duration):.3f}",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(output_path),
            ]
        )
        return output_path

    batch_files: list[tuple[Path, int]] = []
    ready_sorted = sorted(ready, key=lambda u: float(u["start_time"]))
    for batch_idx in range(0, len(ready_sorted), batch_size):
        chunk = ready_sorted[batch_idx : batch_idx + batch_size]
        batch_start = max(0.0, float(chunk[0]["start_time"]))
        # Span only this batch's local time window (saves tens of GB of temp WAVs on 2–4h videos!)
        batch_end = max(
            float(u.get("end_time") or float(u["start_time"]) + 10.0) for u in chunk
        ) + 8.0
        batch_dur = max(1.0, min(total_duration - batch_start + 2.0, batch_end - batch_start))
        batch_out = work_dir / f"vo_batch_{batch_idx:05d}.mp3"
        inputs: list[str] = ["-f", "lavfi", "-t", f"{batch_dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        filters: list[str] = []
        mix_labels: list[str] = ["[0:a]"]
        for i, u in enumerate(chunk, start=1):
            inputs.extend(["-i", str(u["tts_audio_path"])])
            rel_delay_ms = max(0, int(round((float(u["start_time"]) - batch_start) * 1000)))
            filters.append(
                f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo,adelay={rel_delay_ms}|{rel_delay_ms}[a{i}]"
            )
            mix_labels.append(f"[a{i}]")
        filter_complex = (
            ";".join(filters)
            + f";{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0[out]"
        )
        run_ffmpeg(
            [
                *inputs,
                "-filter_complex",
                filter_complex,
                "-map",
                "[out]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "160k",
                str(batch_out),
            ],
            timeout=600,
        )
        batch_files.append((batch_out, int(round(batch_start * 1000))))

    final_inputs: list[str] = ["-f", "lavfi", "-t", f"{max(1.0, total_duration):.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    final_filters: list[str] = []
    final_labels: list[str] = ["[0:a]"]
    for idx, (bf, delay_ms) in enumerate(batch_files, start=1):
        final_inputs.extend(["-i", str(bf)])
        final_filters.append(
            f"[{idx}:a]aformat=sample_rates=44100:channel_layouts=stereo,adelay={delay_ms}|{delay_ms}[b{idx}]"
        )
        final_labels.append(f"[b{idx}]")
    final_complex = (
        ";".join(final_filters)
        + f";{''.join(final_labels)}amix=inputs={len(final_labels)}:duration=first:normalize=0,alimiter=limit=0.95[out]"
    )
    run_ffmpeg(
        [
            *final_inputs,
            "-filter_complex",
            final_complex,
            "-map",
            "[out]",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            str(output_path),
        ],
        timeout=900,
    )

    for bf, _ in batch_files:
        bf.unlink(missing_ok=True)
    return output_path


def export_dubbed_media(
    source_media: Path,
    original_audio: Path,
    voiceover_audio: Path,
    output_path: Path,
    is_video: bool,
    original_volume: float = 0.15,
    voiceover_volume: float = 1.0,
    auto_duck: bool = True,
) -> Path:
    """Export final dubbed MP4 (stream-copied video) or MP3 with smooth sidechain ducking."""
    orig_v = max(0.0, min(1.0, original_volume))
    vo_v = max(0.0, min(1.5, voiceover_volume))

    if auto_duck and orig_v > 0.01:
        # Sidechain compress original audio whenever voiceover speaks for smooth podcast ducking
        audio_filter = (
            f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={orig_v:.3f}[orig];"
            f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vo_v:.3f},asplit=2[vo_sc][vo_mix];"
            f"[orig][vo_sc]sidechaincompress=threshold=0.02:ratio=8:attack=120:release=450[ducked];"
            f"[ducked][vo_mix]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
        )
    else:
        audio_filter = (
            f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={orig_v:.3f}[orig];"
            f"[2:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={vo_v:.3f}[vo_mix];"
            f"[orig][vo_mix]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
        )

    if is_video:
        run_ffmpeg(
            [
                "-i",
                str(source_media),
                "-i",
                str(original_audio),
                "-i",
                str(voiceover_audio),
                "-filter_complex",
                audio_filter,
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(output_path),
            ],
            timeout=900,
        )
    else:
        run_ffmpeg(
            [
                "-i",
                str(original_audio),
                "-i",
                str(original_audio),
                "-i",
                str(voiceover_audio),
                "-filter_complex",
                audio_filter,
                "-map",
                "[aout]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                str(output_path),
            ],
            timeout=900,
        )
    return output_path
