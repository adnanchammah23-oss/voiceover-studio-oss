from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

from audio_utils import pick_best_reference_segment
from db import init_db
from ingest import _classify_yt_dlp_error as classify_yt_dlp_error
from main import _friendly_url_title, app
from pipeline import _sanitize_error
from providers import FISH_FREE_MODEL, _is_blocked_voice as is_celebrity_voice


def test_free_model_is_enforced():
    assert FISH_FREE_MODEL == "s2.1-pro-free"


def test_celebrity_guardrail_blocks_real_people():
    assert is_celebrity_voice("Kanye West", "rapper voice") is True
    assert is_celebrity_voice("Donald Trump", "politician") is True
    assert is_celebrity_voice("Warm Male Narrator", "clear podcast voice") is False


def test_geo_error_classification():
    assert classify_yt_dlp_error("ERROR: Video unavailable. The uploader has not made this video available in your country") == "geo_blocked"
    assert classify_yt_dlp_error("ERROR: Sign in to confirm you're not a bot") == "bot_or_auth"
    assert classify_yt_dlp_error("ERROR: Network timeout") == "download_failed"


def test_reference_segment_picker_prefers_clean_non_overlapping():
    utts = [
        {"speaker_id": "s1", "start_time": 0.0, "end_time": 2.0, "source_text": "Oi"},
        {"speaker_id": "s2", "start_time": 1.5, "end_time": 4.0, "source_text": "Overlap"},
        {"speaker_id": "s1", "start_time": 10.0, "end_time": 26.0, "source_text": "Este trecho limpo de dezesseis segundos sem sobreposicao."},
    ]
    seg = pick_best_reference_segment(utts, "s1")
    assert seg is not None
    start, end, text = seg
    assert start == 10.0
    assert end == 26.0
    assert "dezesseis" in text


def test_error_sanitization_and_friendly_url_title():
    cleaned = _sanitize_error("ffmpeg failed on /home/ubuntu/repos/voiceover-studio/data/abc/source.txt")
    assert "/home/ubuntu" not in cleaned
    assert "[local file]" in cleaned
    assert _friendly_url_title("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "YouTube Video (dQw4w9WgXcQ)"
    assert _friendly_url_title("https://youtu.be/abc123") == "YouTube Video (abc123)"


def test_upload_rejects_non_media_without_leaking_paths():
    init_db()
    client = TestClient(app)
    resp = client.post(
        "/api/projects/from-upload",
        data={"source_lang": "pt", "target_lang": "en", "deepgram_api_key": "test-key"},
        files={"file": ("notes.txt", b"not a video", "text/plain")},
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "Unsupported file type" in detail
    assert "/home/" not in detail


def test_demo_spoken_merge_undo_stale_mix_and_keyless_update():
    init_db()
    client = TestClient(app)
    r = client.post("/api/projects/demo")
    assert r.status_code == 200
    data = r.json()
    proj = data["project"]
    pid = proj["id"]
    assert proj["is_demo"] == 1
    assert len(data["speakers"]) == 4
    assert len(data["utterances"]) == 6
    assert proj["mix_outdated"] is False

    # Rounded durations (no float artifacts)
    for sp in data["speakers"]:
        assert sp["speaking_seconds"] == round(sp["speaking_seconds"], 1)
        assert sp["ref_duration"] == round(sp["ref_duration"], 1)

    # Changing a speaker voice marks utterances pending & mix_outdated = True
    s0 = data["speakers"][0]
    r_upd = client.patch(
        f"/api/projects/{pid}/speakers/{s0['id']}",
        json={"voice_mode": "stock", "stock_voice_id": "curated_female_host", "stock_voice_name": "Friendly Female Host"},
    )
    assert r_upd.status_code == 200
    after_upd = client.get(f"/api/projects/{pid}").json()
    assert after_upd["project"]["mix_outdated"] is True
    assert after_upd["project"]["pending_tts_count"] >= 1

    # Merge + Undo Merge
    s1 = data["speakers"][1]
    r_merge = client.post(
        f"/api/projects/{pid}/speakers/merge",
        json={"source_speaker_id": s1["id"], "target_speaker_id": s0["id"]},
    )
    assert r_merge.status_code == 200
    merged = r_merge.json()
    assert len(merged["speakers"]) == 3
    assert merged["project"]["can_undo_merge"] is True

    r_undo = client.post(f"/api/projects/{pid}/speakers/undo-merge")
    assert r_undo.status_code == 200
    undone = r_undo.json()
    assert len(undone["speakers"]) == 4

    # Keyless demo synthesis succeeds without Fish key
    r_syn = client.post(f"/api/projects/{pid}/synthesize", json={"fish_api_key": None, "force_regenerate": False})
    assert r_syn.status_code == 200
    assert r_syn.json()["model"] == "demo-local"

    # Export works
    r_exp = client.post(
        f"/api/projects/{pid}/export",
        json={"original_volume": 0.15, "voiceover_volume": 1.0, "auto_duck": True},
    )
    assert r_exp.status_code == 200
    assert r_exp.json()["filename"] == "dubbed_export.mp4"

    # Cleanup
    client.delete(f"/api/projects/{pid}")


def test_translation_cleanup_and_voice_defaults():
    from fastapi.testclient import TestClient
    from main import app
    from providers import _polish_english_translation, merge_fragmented_utterances, parse_fish_voice_id

    merged = merge_fragmented_utterances([
        {"speaker": 1, "start": 38.4, "end": 40.3, "text": "venceu o 2º"},
        {"speaker": 1, "start": 41.3, "end": 57.1, "text": "mandato dela."},
        {"speaker": 0, "start": 57.5, "end": 60.0, "text": "Sim."},
    ])
    assert len(merged) == 2
    assert "venceu o 2º mandato dela." in merged[0]["text"]

    assert "pro-American" in _polish_english_translation("He is an Americaanophile.")
    assert "second term" in _polish_english_translation("She won her 2nd mandate.")

    assert parse_fish_voice_id("https://fish.audio/m/52837cf9bd91404883959110c3b44987/") == "52837cf9bd91404883959110c3b44987"
    assert parse_fish_voice_id("not-a-valid-id") is None

    client = TestClient(app)
    r_put = client.put(
        "/api/voices/defaults/0",
        json={"voice_id": "2b123a520d8946839a339de6768508d9", "voice_name": "English", "voice_mode": "stock"},
    )
    assert r_put.status_code == 200
    r_get = client.get("/api/voices/defaults")
    assert r_get.status_code == 200
    assert any(d["slot_index"] == 0 and d["voice_id"] == "2b123a520d8946839a339de6768508d9" for d in r_get.json()["defaults"])


def test_consolidate_top5_and_bulk_clone():
    """Top 5 speakers by talk time stay distinct, #6+ group into Other Speakers, and bulk clone skips background."""
    from db import create_project, delete_project, replace_utterances, upsert_speakers

    proj = create_project(title="Many Speakers Show", source_type="upload")
    pid = proj["id"]
    try:
        speakers = []
        utts = []
        # 8 speakers with varying speaking times (speaker 7 talks most, speaker 0 least)
        for i in range(8):
            sid = f"spk_{pid[-6:]}_{i}"
            dur = float((i + 1) * 10)
            speakers.append(
                {
                    "id": sid,
                    "speaker_index": i,
                    "label": f"Speaker {i + 1}",
                    "color": "#6366f1",
                    "voice_mode": "stock",
                    "stock_voice_id": "default",
                    "stock_voice_name": "Default",
                    "ref_audio_path": f"/tmp/fake_{i}.wav",
                    "ref_text": "hello",
                    "ref_duration": 12.0,
                    "utterance_count": 1,
                    "speaking_seconds": dur,
                }
            )
            utts.append(
                {
                    "id": f"utt_{i}",
                    "seq": i,
                    "speaker_id": sid,
                    "start_time": float(i * 100),
                    "end_time": float(i * 100) + dur,
                    "source_text": f"Linha {i}",
                    "translated_text": f"Line {i}",
                    "tts_status": "pending",
                }
            )
        upsert_speakers(pid, speakers)
        replace_utterances(pid, utts)

        client = TestClient(app)
        res = client.post(f"/api/projects/{pid}/speakers/consolidate?max_main=5")
        assert res.status_code == 200
        body = res.json()
        assert len(body["speakers"]) == 6  # 5 main + 1 Other Speakers
        assert body["speakers"][0]["speaking_seconds"] == 80.0
        assert body["speakers"][-1]["label"].startswith("Other Speakers (3 grouped)")
        assert body["speakers"][-1]["speaking_seconds"] == 60.0  # 10 + 20 + 30

        res_clone = client.post(
            f"/api/projects/{pid}/speakers/bulk-mode",
            json={"voice_mode": "clone", "include_background": False},
        )
        assert res_clone.status_code == 200
        spks = res_clone.json()["speakers"]
        assert all(s["voice_mode"] == "clone" for s in spks[:5])
        assert spks[5]["voice_mode"] == "stock"
    finally:
        delete_project(pid)


def test_trim_timestamp_persists_per_project(tmp_path, monkeypatch):
    import db

    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "studio.db")
    db.init_db()
    first = db.create_project("Interview", "upload")
    second = db.create_project("Trailer", "upload")
    db.update_project(first["id"], start_from_seconds=42.5)
    db.init_db()
    assert db.get_project(first["id"])["start_from_seconds"] == 42.5
    assert db.get_project(second["id"])["start_from_seconds"] == 0
