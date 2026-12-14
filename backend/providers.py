from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

import httpx
import msgpack
from deep_translator import GoogleTranslator

# Requested Fish Audio model. Billing depends on the provider account.
FISH_FREE_MODEL = "s2.1-pro-free"


class InvalidDeepgramKeyError(RuntimeError):
    pass


class InvalidFishKeyError(RuntimeError):
    pass


# Guardrail: exclude real-person / celebrity voice models from public library search results.
_BLOCKED_VOICE_TERMS = (
    "kanye",
    "ye west",
    "trump",
    "biden",
    "obama",
    "elon",
    "musk",
    "taylor swift",
    "drake",
    "rogan",
    "morgan freeman",
    "snoop",
    "eminem",
    "mrbeast",
    "celebrity",
)

CURATED_STOCK_VOICES: list[dict[str, str]] = [
    {
        "id": "default",
        "name": "Fish Default — Clear Studio Host",
        "style": "Neutral, warm podcast narrator (built-in default)",
        "gender": "neutral",
    },
    {
        "id": "search:warm male podcast narrator",
        "name": "Warm Male Host (Auto-pick from Fish Library)",
        "style": "Deep, conversational English podcast host",
        "gender": "male",
    },
    {
        "id": "search:friendly female podcast host",
        "name": "Friendly Female Host (Auto-pick from Fish Library)",
        "style": "Clear, expressive conversational voice",
        "gender": "female",
    },
    {
        "id": "search:energetic male commentator",
        "name": "Energetic Male Guest (Auto-pick from Fish Library)",
        "style": "Upbeat, engaging discussion voice",
        "gender": "male",
    },
    {
        "id": "search:calm female documentary narrator",
        "name": "Calm Female Guest (Auto-pick from Fish Library)",
        "style": "Measured, articulate studio voice",
        "gender": "female",
    },
]


def _is_blocked_voice(title: str, description: str = "") -> bool:
    haystack = f"{title} {description}".lower()
    return any(term in haystack for term in _BLOCKED_VOICE_TERMS)


async def validate_deepgram_key(api_key: str) -> tuple[bool, str]:
    """Quick, zero-cost validation of a Deepgram API key before downloading any video."""
    key = api_key.strip()
    if not key:
        return False, "Deepgram API key is missing."
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.deepgram.com/v1/projects",
                headers={"Authorization": f"Token {key}"},
            )
        if resp.status_code == 200:
            return True, "Valid Deepgram key."
        if resp.status_code in (401, 403):
            return False, "Deepgram rejected this API key. Check that you copied the full key from console.deepgram.com."
        return False, f"Deepgram verification returned HTTP {resp.status_code}."
    except Exception:
        return False, "Could not reach Deepgram to verify your API key. Check your internet connection."


async def validate_fish_key(api_key: str) -> tuple[bool, str]:
    """Quick, zero-cost validation of a Fish Audio API key."""
    key = api_key.strip()
    if not key:
        return False, "Fish Audio API key is missing."
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.fish.audio/model",
                headers={"Authorization": f"Bearer {key}"},
                params={"page_size": 1},
            )
        if resp.status_code == 200:
            return True, "Valid Fish Audio key."
        if resp.status_code in (401, 403):
            return False, "Fish Audio rejected this API key. Check your key at fish.audio/app/api-keys."
        return False, f"Fish Audio verification returned HTTP {resp.status_code}."
    except Exception:
        return False, "Could not reach Fish Audio to verify your API key. Check your internet connection."


async def _stream_file_chunks(path: Path, chunk_size: int = 256 * 1024):
    """Yield file bytes in bounded chunks so 4-hour audio never loads into RAM."""
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk


async def transcribe_deepgram(
    audio_path: Path,
    api_key: str,
    source_lang: str = "pt",
) -> tuple[list[dict[str, Any]], str | None]:
    """Batch-transcribe and diarize full audio with Deepgram Nova-3 + streaming upload."""
    params = {
        "model": "nova-3",
        "diarize": "true",
        "smart_format": "true",
        "punctuate": "true",
        "utterances": "true",
        "utt_split": "0.9",
    }
    if source_lang and source_lang != "auto":
        params["language"] = source_lang
    else:
        params["detect_language"] = "true"

    headers = {
        "Authorization": f"Token {api_key.strip()}",
        "Content-Type": "audio/mpeg",
        "Content-Length": str(audio_path.stat().st_size),
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(660.0, connect=30.0)) as client:
        resp = await client.post(
            "https://api.deepgram.com/v1/listen",
            params=params,
            headers=headers,
            content=_stream_file_chunks(audio_path),
        )
    if resp.status_code in (401, 403):
        raise InvalidDeepgramKeyError(
            "Deepgram rejected your API key. Open API Keys & Geo-Proxy to fix it, then click Retry."
        )
    if resp.status_code >= 400:
        raise RuntimeError(
            f"Deepgram transcription failed (HTTP {resp.status_code}). Check your account balance or try again."
        )

    payload = resp.json()
    results = payload.get("results", {})
    channels = results.get("channels", [])
    detected_lang = channels[0].get("detected_language") if channels else None
    raw_utts = results.get("utterances") or []

    if not raw_utts:
        words = channels[0]["alternatives"][0].get("words", []) if channels else []
        grouped: list[dict[str, Any]] = []
        for w in words:
            spk = int(w.get("speaker", 0))
            token = w.get("punctuated_word") or w.get("word") or ""
            if not grouped or grouped[-1]["speaker"] != spk or (w["start"] - grouped[-1]["end"] > 1.2):
                grouped.append(
                    {
                        "speaker": spk,
                        "start": float(w["start"]),
                        "end": float(w["end"]),
                        "transcript": token,
                    }
                )
            else:
                grouped[-1]["end"] = float(w["end"])
                grouped[-1]["transcript"] += f" {token}"
        raw_utts = grouped

    cleaned: list[dict[str, Any]] = []
    for u in raw_utts:
        text = (u.get("transcript") or "").strip()
        if not text:
            continue
        cleaned.append(
            {
                "speaker": int(u.get("speaker", 0)),
                "start": float(u.get("start", 0.0)),
                "end": float(u.get("end", 0.0)),
                "text": text,
            }
        )
    return cleaned, detected_lang


def merge_fragmented_utterances(
    utterances: list[dict[str, Any]],
    max_gap: float = 1.6,
    max_merged_duration: float = 35.0,
) -> list[dict[str, Any]]:
    """Merge mid-sentence Deepgram splits from the same speaker so translation keeps full context."""
    if not utterances:
        return []
    merged: list[dict[str, Any]] = [dict(utterances[0])]
    for u in utterances[1:]:
        prev = merged[-1]
        same_speaker = prev["speaker"] == u["speaker"]
        gap = float(u["start"]) - float(prev["end"])
        prev_text = prev["text"].strip()
        ends_sentence = bool(prev_text) and prev_text[-1] in ".!?"
        new_dur = float(u["end"]) - float(prev["start"])
        if same_speaker and gap <= max_gap and not ends_sentence and new_dur <= max_merged_duration:
            prev["end"] = u["end"]
            prev["text"] = f"{prev_text} {u['text'].strip()}".strip()
        else:
            merged.append(dict(u))
    return merged


_PT_EN_IDIOM_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bamerica+nophile\b", re.I), "pro-American"),
    (re.compile(r"\b2nd mandate\b", re.I), "second term"),
    (re.compile(r"\bsecond mandate\b", re.I), "second term"),
    (re.compile(r"\b(her|his|their|the) mandate\b", re.I), r"\1 term"),
    (re.compile(r"\bno such thing as a softie here\b", re.I), "you don't get an easy ride here"),
    (re.compile(r"\bthere'?s no softie here\b", re.I), "it's not easy here"),
    (re.compile(r"\b3 employees at home, people who sleep\b", re.I), "three live-in housekeepers at home"),
    (re.compile(r"\bno, no, no, I\b", re.I), "no, wait—I"),
    (re.compile(r"\b(ah|uh|eh),\s*", re.I), ""),
    (re.compile(r"\s+([,.!?;:])"), r"\1"),
    (re.compile(r"\s{2,}"), " "),
]


def _polish_english_translation(text: str) -> str:
    """Clean up common literal Portuguese -> English podcast translation artifacts."""
    out = text.strip()
    if not out:
        return out
    for pattern, repl in _PT_EN_IDIOM_FIXES:
        out = pattern.sub(repl, out)
    out = out.strip()
    if out and out[0].islower():
        out = out[0].upper() + out[1:]
    return out


def _translate_via_gtx(text: str, src: str, tgt: str) -> str:
    r = httpx.post(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": src, "tl": tgt, "dt": "t"},
        data={"q": text},
        timeout=20.0,
    )
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list) and data and isinstance(data[0], list):
        return "".join(part[0] for part in data[0] if isinstance(part, list) and part and part[0]).strip()
    raise RuntimeError("Unexpected translation response")


_ARGOS_READY_PAIRS: set[tuple[str, str]] = set()


def _ensure_argos_pair(src: str, tgt: str) -> bool:
    """Ensure local offline Argos Translate neural package is installed for (src, tgt)."""
    base_src = src.split("-")[0].lower()
    base_tgt = tgt.split("-")[0].lower()
    if base_src == "auto":
        base_src = "pt"
    pair = (base_src, base_tgt)
    if pair in _ARGOS_READY_PAIRS:
        return True
    try:
        import argostranslate.package
        import argostranslate.translate

        installed = argostranslate.translate.get_installed_languages()
        from_lang = next((l for l in installed if l.code == base_src), None)
        if from_lang and any(t.to_lang.code == base_tgt for t in from_lang.translations_from):
            _ARGOS_READY_PAIRS.add(pair)
            return True

        argostranslate.package.update_package_index()
        avail = argostranslate.package.get_available_packages()
        pkg = next((p for p in avail if p.from_code == base_src and p.to_code == base_tgt), None)
        if not pkg:
            return False
        argostranslate.package.install_from_path(pkg.download())
        _ARGOS_READY_PAIRS.add(pair)
        return True
    except Exception:
        return False


def _translate_via_argos(text: str, src: str, tgt: str) -> str | None:
    clean = text.strip()
    if not clean:
        return ""
    base_src = "pt" if src == "auto" else src.split("-")[0].lower()
    base_tgt = tgt.split("-")[0].lower()
    if not _ensure_argos_pair(base_src, base_tgt):
        return None
    try:
        import argostranslate.translate

        return (argostranslate.translate.translate(clean, base_src, base_tgt) or "").strip()
    except Exception:
        return None


def _translate_single_free(text: str, src: str, tgt: str) -> str:
    clean = text.strip()
    if not clean:
        return ""
    argos_out = _translate_via_argos(clean, src, tgt)
    if argos_out:
        return argos_out
    try:
        out = _translate_via_gtx(clean, src, tgt)
        if out:
            return out
    except Exception:
        pass
    try:
        from deep_translator import MyMemoryTranslator

        mm_src = "pt-BR" if src.startswith("pt") else src
        mm_tgt = "en-US" if tgt == "en" else tgt
        if len(clean) <= 450:
            out = (MyMemoryTranslator(source=mm_src, target=mm_tgt).translate(clean) or "").strip()
            if out:
                return out
    except Exception:
        pass
    try:
        out = (GoogleTranslator(source=src, target=tgt).translate(clean) or "").strip()
        if out:
            return out
    except Exception:
        pass
    return clean


def translate_texts_free(
    texts: list[str],
    source_lang: str = "pt",
    target_lang: str = "en",
    on_progress: Any | None = None,
) -> list[str]:
    """Free translation with unlimited local offline neural model (Argos) + web fallbacks.

    For long videos (>30 utterances) or when web translators rate-limit (HTTP 429),
    uses local offline Argos Translate so 2-4 hour transcripts never stall.
    """
    if not texts:
        return []
    src = "pt" if source_lang.startswith("pt") else ("auto" if source_lang == "auto" else source_lang)
    if src == target_lang:
        return list(texts)

    total = len(texts)
    results: list[str] = [""] * total

    # Long videos (>30 utterances): go straight to unlimited local offline neural translation
    use_argos_primary = total > 30 and _ensure_argos_pair(src, target_lang)
    if use_argos_primary:
        base_src = "pt" if src == "auto" else src.split("-")[0].lower()
        base_tgt = target_lang.split("-")[0].lower()
        import argostranslate.translate

        for i, t in enumerate(texts):
            clean_t = t.strip()
            if clean_t:
                try:
                    results[i] = (argostranslate.translate.translate(clean_t, base_src, base_tgt) or clean_t).strip()
                except Exception:
                    results[i] = clean_t
            if on_progress and (i % 10 == 0 or i == total - 1):
                try:
                    on_progress(i + 1, total)
                except Exception:
                    pass
        if target_lang == "en":
            return [_polish_english_translation(r) for r in results]
        return results

    sep = "\n<<<SEG_BREAK>>>\n"
    batch_indices: list[int] = []
    batch_texts: list[str] = []
    batch_chars = 0
    done = 0

    def flush() -> None:
        nonlocal batch_indices, batch_texts, batch_chars, done
        if not batch_indices:
            return
        joined = sep.join(batch_texts)
        try:
            translated = _translate_via_gtx(joined, src, target_lang)
            parts = [p.strip() for p in re.split(r"\s*<<<SEG_BREAK>>>\s*", translated)]
            if len(parts) == len(batch_indices):
                for idx, part in zip(batch_indices, parts):
                    results[idx] = part
            else:
                for idx, txt in zip(batch_indices, batch_texts):
                    results[idx] = _translate_single_free(txt, src, target_lang)
        except Exception:
            for idx, txt in zip(batch_indices, batch_texts):
                results[idx] = _translate_single_free(txt, src, target_lang)
        done += len(batch_indices)
        if on_progress:
            try:
                on_progress(done, total)
            except Exception:
                pass
        batch_indices = []
        batch_texts = []
        batch_chars = 0

    for i, t in enumerate(texts):
        clean_t = t.strip()
        if batch_chars + len(clean_t) + len(sep) > 1800 and batch_indices:
            flush()
        batch_indices.append(i)
        batch_texts.append(clean_t)
        batch_chars += len(clean_t) + len(sep)
    flush()
    if target_lang == "en":
        return [_polish_english_translation(r) for r in results]
    return results


def parse_fish_voice_id(raw: str) -> str | None:
    """Extract a Fish Audio 32-char hex model ID from a fish.audio URL or raw ID."""
    s = (raw or "").strip()
    if not s:
        return None
    m = re.search(r"(?:fish\.audio/m/|/model/)?([a-f0-9]{32})", s, re.I)
    return m.group(1).lower() if m else None


def _extract_sample_url(item: dict[str, Any]) -> str | None:
    samples = item.get("samples") or []
    if isinstance(samples, list):
        for s in samples:
            if isinstance(s, dict) and s.get("audio"):
                return str(s["audio"])
    return None


async def fetch_fish_voice_by_id(api_key: str, raw_id_or_url: str) -> dict[str, Any]:
    """Look up a specific Fish Audio voice by URL or ID, returning name + free sample preview URL."""
    vid = parse_fish_voice_id(raw_id_or_url)
    if not vid:
        raise RuntimeError("Enter a valid Fish Audio voice URL (fish.audio/m/...) or 32-character voice ID.")
    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(f"https://api.fish.audio/model/{vid}", headers=headers)
    if resp.status_code in (401, 403):
        raise InvalidFishKeyError("Fish Audio rejected your API key. Check it in API Keys & Geo-Proxy.")
    if resp.status_code == 404:
        raise RuntimeError("That Fish Audio voice ID was not found.")
    if resp.status_code >= 400:
        raise RuntimeError(f"Fish Audio voice lookup failed (HTTP {resp.status_code}).")
    item = resp.json()
    title = (item.get("title") or "Fish Voice").strip()
    desc = (item.get("description") or "").strip()
    if _is_blocked_voice(title, desc):
        raise RuntimeError("Real-celebrity/impersonation voices are disabled in Voiceover Studio.")
    author = item.get("author") or {}
    return {
        "id": item.get("_id") or vid,
        "name": title,
        "style": (desc[:90] + "...") if len(desc) > 90 else desc,
        "languages": item.get("languages") or [],
        "sample_url": _extract_sample_url(item),
        "author": author.get("nickname") if isinstance(author, dict) else None,
        "uses": item.get("task_count") or 0,
    }


async def search_fish_stock_voices(
    api_key: str,
    query: str = "podcast",
    language: str = "en",
    page_size: int = 12,
) -> list[dict[str, Any]]:
    """Search Fish Audio public voice library, sorted by popularity, with free sample preview URLs."""
    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    params: dict[str, Any] = {"page_size": page_size, "sort_by": "task_count"}
    if query and query.strip():
        params["title"] = query.strip()
    if language:
        params["language"] = language
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get("https://api.fish.audio/model", headers=headers, params=params)
    if resp.status_code in (401, 403):
        raise InvalidFishKeyError("Fish Audio rejected your API key. Check it in API Keys & Geo-Proxy.")
    if resp.status_code >= 400:
        raise RuntimeError(f"Fish Audio library lookup failed (HTTP {resp.status_code}).")
    items = resp.json().get("items") or []
    filtered: list[dict[str, Any]] = []
    for item in items:
        title = (item.get("title") or "Untitled Voice").strip()
        desc = (item.get("description") or "").strip()
        if _is_blocked_voice(title, desc):
            continue
        author = item.get("author") or {}
        filtered.append(
            {
                "id": item.get("_id") or item.get("id"),
                "name": title,
                "style": (desc[:90] + "...") if len(desc) > 90 else desc,
                "languages": item.get("languages") or [],
                "sample_url": _extract_sample_url(item),
                "author": author.get("nickname") if isinstance(author, dict) else None,
                "uses": item.get("task_count") or 0,
            }
        )
    return filtered


async def resolve_stock_voice_details(
    api_key: str, stock_voice_id: str | None
) -> tuple[str | None, str | None]:
    if not stock_voice_id or stock_voice_id == "default":
        return None, None
    if stock_voice_id.startswith("search:"):
        q = stock_voice_id.split("search:", 1)[1].strip()
        matches = await search_fish_stock_voices(api_key, query=q, language="en", page_size=8)
        if matches:
            return matches[0]["id"], matches[0].get("name") or matches[0]["id"]
        return None, None
    return stock_voice_id, None


async def resolve_stock_voice_id(api_key: str, stock_voice_id: str | None) -> str | None:
    vid, _ = await resolve_stock_voice_details(api_key, stock_voice_id)
    return vid


async def synthesize_fish_tts(
    api_key: str,
    text: str,
    output_path: Path,
    reference_id: str | None = None,
    reference_audio_path: Path | None = None,
    reference_text: str | None = None,
    max_retries: int = 4,
) -> Path:
    """Synthesize speech using strictly Fish Audio's free model (s2.1-pro-free)."""
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "model": FISH_FREE_MODEL,
    }

    use_clone = bool(reference_audio_path and reference_audio_path.exists())
    if use_clone:
        raw_audio = reference_audio_path.read_bytes()  # type: ignore[union-attr]
        payload = {
            "text": text,
            "format": "mp3",
            "mp3_bitrate": 128,
            "normalize": True,
            "references": [
                {
                    "audio": raw_audio,
                    "text": (reference_text or "").strip(),
                }
            ],
        }
        headers["Content-Type"] = "application/msgpack"
        body = msgpack.packb(payload, use_bin_type=True)
    else:
        payload_json: dict[str, Any] = {
            "text": text,
            "format": "mp3",
            "mp3_bitrate": 128,
            "normalize": True,
        }
        if reference_id:
            payload_json["reference_id"] = reference_id
        headers["Content-Type"] = "application/json"
        body = None

    last_status = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as client:
        for attempt in range(max_retries):
            if use_clone:
                resp = await client.post("https://api.fish.audio/v1/tts", headers=headers, content=body)
            else:
                resp = await client.post("https://api.fish.audio/v1/tts", headers=headers, json=payload_json)

            if resp.status_code == 200:
                output_path.write_bytes(resp.content)
                return output_path
            last_status = resp.status_code
            if resp.status_code in (401, 403):
                raise InvalidFishKeyError(
                    "Fish Audio rejected your API key. Open API Keys & Geo-Proxy to fix it, then click Retry."
                )
            if resp.status_code in (429, 500, 502, 503, 504):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            break
    raise RuntimeError(
        f"Fish Audio synthesis failed on {FISH_FREE_MODEL} (HTTP {last_status}). Try again in a moment."
    )
