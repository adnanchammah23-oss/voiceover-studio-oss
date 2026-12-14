from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont

from audio_utils import build_voiceover_track, fit_clip_to_window, probe_media, run_ffmpeg
from db import create_project, project_dir, replace_utterances, update_project, upsert_speakers
from pipeline import SPEAKER_COLORS

DEMO_SPEAKERS: list[dict[str, Any]] = [
    {"name": "Lucas (Host)", "initials": "LU", "role": "Host · São Paulo", "en_tld": "com", "pitch": 0.90},
    {"name": "Mariana (Guest 1)", "initials": "MA", "role": "AI Engineer", "en_tld": "co.uk", "pitch": 1.07},
    {"name": "Rafael (Guest 2)", "initials": "RA", "role": "Podcast Producer", "en_tld": "com.au", "pitch": 0.84},
    {"name": "Camila (Guest 3)", "initials": "CA", "role": "Creator Lead", "en_tld": "ca", "pitch": 1.13},
]

DEMO_TURNS: list[dict[str, Any]] = [
    {
        "speaker": 0,
        "start": 0.4,
        "end": 5.4,
        "pt": "Bem-vindos ao podcast! Hoje vamos falar sobre dublagem com várias vozes para vídeos longos.",
        "en": "Welcome to the podcast! Today we are talking about multi-speaker dubbing for long-form videos.",
    },
    {
        "speaker": 1,
        "start": 5.7,
        "end": 11.2,
        "pt": "Obrigado pelo convite! Poder assistir qualquer conversa em português traduzida para o inglês muda tudo.",
        "en": "Thanks for having me! Watching any Portuguese conversation translated smoothly into English changes everything.",
    },
    {
        "speaker": 2,
        "start": 11.6,
        "end": 17.0,
        "pt": "Exatamente. As extensões de navegador sempre travam e misturam todas as pessoas numa voz robótica.",
        "en": "Exactly. Browser extensions always lag and mash every speaker together into one robotic voice.",
    },
    {
        "speaker": 3,
        "start": 17.4,
        "end": 23.0,
        "pt": "Por isso manter quatro ou cinco vozes distintas com o áudio original suavizado faz toda a diferença.",
        "en": "That is why keeping four or five distinct voices with smoothly ducked original audio makes all the difference.",
    },
    {
        "speaker": 0,
        "start": 23.4,
        "end": 28.6,
        "pt": "E com episódios de até quatro horas, processar em lote mantém a sincronização perfeita até o final.",
        "en": "And for episodes up to four hours long, batch processing keeps timing locked in until the very end.",
    },
    {
        "speaker": 1,
        "start": 29.0,
        "end": 34.0,
        "pt": "Além disso, clonar a voz real de cada participante deixa o resultado muito mais natural.",
        "en": "Plus, cloning each speaker's real voice makes the whole episode feel much more natural.",
    },
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _render_studio_frame(out_png: Path) -> None:
    """Render a crisp 1280x720 4-speaker podcast studio backdrop."""
    img = Image.new("RGB", (1280, 720), "#0b1120")
    draw = ImageDraw.Draw(img)

    title_font = _load_font(28)
    sub_font = _load_font(16)
    name_font = _load_font(22)
    initials_font = _load_font(34)

    # Top studio bar
    draw.rounded_rectangle([(40, 28), (1240, 96)], radius=14, fill="#111827", outline="#1f2937", width=2)
    draw.ellipse([(64, 52), (82, 70)], fill="#ef4444")
    draw.text((96, 46), "BRASIL TECH PODCAST · EP. 42 (PT -> EN DEMO)", fill="#f8fafc", font=title_font)
    draw.text((1030, 52), "4 SPEAKERS · LIVE", fill="#94a3b8", font=sub_font)

    # 2x2 Speaker Studio Tiles
    coords = [
        (40, 120, 625, 395),
        (655, 120, 1240, 395),
        (40, 415, 625, 690),
        (655, 415, 1240, 690),
    ]
    for idx, (x1, y1, x2, y2) in enumerate(coords):
        sp = DEMO_SPEAKERS[idx]
        color = SPEAKER_COLORS[idx % len(SPEAKER_COLORS)]
        draw.rounded_rectangle([(x1, y1), (x2, y2)], radius=18, fill="#131c31", outline="#26334d", width=2)
        cx, cy = (x1 + x2) // 2, y1 + 108
        r = 52
        draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], fill=color)
        draw.text((cx - 24, cy - 20), sp["initials"], fill="#ffffff", font=initials_font)
        draw.text((x1 + 28, y2 - 74), sp["name"], fill="#f1f5f9", font=name_font)
        draw.text((x1 + 28, y2 - 42), sp["role"], fill="#94a3b8", font=sub_font)
        # Studio mic indicator bar
        draw.rounded_rectangle([(x2 - 140, y2 - 58), (x2 - 24, y2 - 30)], radius=10, fill="#1e293b")
        draw.ellipse([(x2 - 126, y2 - 50), (x2 - 114, y2 - 38)], fill=color)
        draw.text((x2 - 106, y2 - 52), "MIC ON", fill="#cbd5e1", font=_load_font(13))

    img.save(out_png)


def synthesize_demo_speech(
    text: str,
    lang: str,
    speaker_index: int,
    out_path: Path,
    voice_mode: str = "clone",
) -> Path:
    """Synthesize real spoken Portuguese or English audio for the keyless Demo via gTTS + FFmpeg pitch shift."""
    sp = DEMO_SPEAKERS[speaker_index % len(DEMO_SPEAKERS)]
    tld = "com.br" if lang == "pt" else sp["en_tld"]
    # Give stock mode a slightly different timbre so toggling Clone vs Stock is audible in demo!
    pitch = sp["pitch"] if voice_mode == "clone" else (sp["pitch"] * (0.94 if speaker_index % 2 == 0 else 1.06))
    raw_mp3 = out_path.with_name(f"raw_gtts_{out_path.name}")
    try:
        gTTS(text=text, lang=lang, tld=tld).save(str(raw_mp3))
        # Pitch-shift without changing speaking duration: asetrate + aresample + atempo
        inv_tempo = max(0.75, min(1.35, 1.0 / pitch))
        run_ffmpeg(
            [
                "-i",
                str(raw_mp3),
                "-ac",
                "1",
                "-ar",
                "44100",
                "-af",
                f"asetrate=44100*{pitch:.3f},aresample=44100,atempo={inv_tempo:.3f},loudnorm=I=-16:TP=-1.5:LRA=11",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
        )
        raw_mp3.unlink(missing_ok=True)
        return out_path
    except Exception:
        # Offline fallback: clean voice-cadence audio so demo never crashes without internet
        raw_mp3.unlink(missing_ok=True)
        freq = 180 + (speaker_index % 4) * 55
        run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"aevalsrc='0.2*sin(2*PI*{freq}*t)*(0.6+0.4*sin(2*PI*4*t))':s=44100:d=2.8",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
        )
        return out_path


def create_demo_project() -> dict[str, Any]:
    """Generate a ready-to-play 4-speaker Portuguese->English podcast demo with real spoken audio."""
    proj = create_project(
        title="Demo: 4-Speaker Brazilian Tech Podcast (PT -> EN)",
        source_type="demo",
        source_url="https://youtube.com/watch?v=demo-pt-podcast",
        source_lang="pt",
        target_lang="en",
        is_demo=True,
    )
    pid = proj["id"]
    pdir = project_dir(pid)
    clips_dir = pdir / "clips"
    refs_dir = pdir / "refs"
    clips_dir.mkdir(exist_ok=True)
    refs_dir.mkdir(exist_ok=True)

    total_dur = 35.0

    # 1. Render crisp 4-speaker studio backdrop & encode MP4 (FFmpeg 5/6/7/8 macOS-safe: no dynamic drawbox expr)
    backdrop = pdir / "studio_backdrop.png"
    video_path = pdir / "source.mp4"
    try:
        _render_studio_frame(backdrop)
        run_ffmpeg(
            [
                "-loop",
                "1",
                "-i",
                str(backdrop),
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=44100:cl=stereo:d={total_dur}",
                "-t",
                f"{total_dur}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "stillimage",
                "-r",
                "15",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(video_path),
            ]
        )
    except Exception:
        # Fallback if Pillow backdrop fails on any platform
        run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=#0b1120:s=1280x720:d={total_dur}:r=15",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=44100:cl=stereo:d={total_dur}",
                "-t",
                f"{total_dur}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(video_path),
            ]
        )
    backdrop.unlink(missing_ok=True)

    # 2. Generate real spoken Portuguese original clips + real spoken English voiceover clips
    pt_utts_for_mix: list[dict[str, Any]] = []
    utterances: list[dict[str, Any]] = []
    speaker_refs: dict[int, tuple[Path, str, float, float, float]] = {}

    speakers: list[dict[str, Any]] = []
    for idx, sp_meta in enumerate(DEMO_SPEAKERS):
        sid = f"spk_{pid[-6:]}_{idx}"
        speakers.append(
            {
                "id": sid,
                "speaker_index": idx,
                "label": sp_meta["name"],
                "color": SPEAKER_COLORS[idx % len(SPEAKER_COLORS)],
                "voice_mode": "clone" if idx < 2 else "stock",
                "stock_voice_id": "default",
                "stock_voice_name": "Fish Default — Clear Studio Host",
                "utterance_count": sum(1 for t in DEMO_TURNS if t["speaker"] == idx),
                "speaking_seconds": round(
                    sum(t["end"] - t["start"] for t in DEMO_TURNS if t["speaker"] == idx), 1
                ),
            }
        )

    for seq, t in enumerate(DEMO_TURNS):
        idx = t["speaker"]
        sid = speakers[idx]["id"]
        uid = f"utt_{uuid.uuid4().hex[:10]}"
        window = max(1.0, (DEMO_TURNS[seq + 1]["start"] if seq + 1 < len(DEMO_TURNS) else total_dur) - t["start"] - 0.1)

        pt_raw = clips_dir / f"pt_raw_{seq:05d}.mp3"
        pt_clip = clips_dir / f"pt_{seq:05d}.mp3"
        synthesize_demo_speech(t["pt"], "pt", idx, pt_raw, voice_mode="clone")
        fit_clip_to_window(pt_raw, window, pt_clip, max_speed=1.18)
        pt_raw.unlink(missing_ok=True)

        if idx not in speaker_refs:
            ref_wav = refs_dir / f"{sid}.wav"
            run_ffmpeg(["-i", str(pt_clip), "-ar", "24000", "-ac", "1", str(ref_wav)])
            ref_dur = round(probe_media(ref_wav)["duration"], 1)
            speaker_refs[idx] = (ref_wav, t["pt"], t["start"], t["end"], ref_dur)

        en_raw = clips_dir / f"en_raw_{seq:05d}.mp3"
        en_clip = clips_dir / f"{seq:05d}_{uid}.mp3"
        synthesize_demo_speech(t["en"], "en", idx, en_raw, voice_mode=speakers[idx]["voice_mode"])
        en_dur, speed_ratio = fit_clip_to_window(en_raw, window, en_clip, max_speed=1.18)
        en_raw.unlink(missing_ok=True)

        pt_utts_for_mix.append({"start_time": t["start"], "tts_audio_path": str(pt_clip)})
        utterances.append(
            {
                "id": uid,
                "seq": seq,
                "speaker_id": sid,
                "start_time": t["start"],
                "end_time": t["end"],
                "source_text": t["pt"],
                "translated_text": t["en"],
                "tts_status": "done",
                "tts_audio_path": str(en_clip),
                "tts_duration": round(en_dur, 2),
                "speed_ratio": round(speed_ratio, 3),
            }
        )

    for idx, sp in enumerate(speakers):
        if idx in speaker_refs:
            ref_wav, ref_text, r_start, r_end, r_dur = speaker_refs[idx]
            sp["ref_audio_path"] = str(ref_wav)
            sp["ref_text"] = ref_text
            sp["ref_start"] = r_start
            sp["ref_end"] = r_end
            sp["ref_duration"] = r_dur

    orig_audio = pdir / "original_audio.mp3"
    vo_audio = pdir / "voiceover_track.mp3"
    build_voiceover_track(pt_utts_for_mix, total_dur, orig_audio, pdir)
    build_voiceover_track(utterances, total_dur, vo_audio, pdir)

    upsert_speakers(pid, speakers)
    replace_utterances(pid, utterances)
    updated = update_project(
        pid,
        status="completed",
        stage="completed",
        progress=1.0,
        duration=total_dur,
        is_video=1,
        media_path=str(video_path),
        original_audio_path=str(orig_audio),
        voiceover_path=str(vo_audio),
    )
    return updated  # type: ignore[return-value]
