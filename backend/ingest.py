from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class IngestResult:
    title: str
    media_path: Path
    proxy_used: bool


class GeoRestrictionError(RuntimeError):
    pass


class BotChallengeError(RuntimeError):
    pass


def _classify_yt_dlp_error(stderr: str) -> str:
    low = stderr.lower()
    if any(
        k in low
        for k in (
            "not available in your country",
            "geo-restricted",
            "blocked it in your country",
            "uploader has not made this video available in your country",
            "this video is not available from your location",
        )
    ):
        return "geo_blocked"
    if any(
        k in low
        for k in (
            "sign in to confirm you’re not a bot",
            "sign in to confirm you're not a bot",
            "confirm your age",
            "cookies",
        )
    ):
        return "bot_or_auth"
    return "download_failed"


def _find_yt_dlp() -> str:
    venv_bin = Path(sys.executable).parent / "yt-dlp"
    if venv_bin.exists():
        return str(venv_bin)
    found = shutil.which("yt-dlp")
    if found:
        return found
    raise RuntimeError(
        "yt-dlp is not installed on this machine. Run 'pip install -r backend/requirements.txt' or upload the video file directly."
    )


def _run_yt_dlp(
    url: str,
    out_dir: Path,
    proxy_url: str | None = None,
    cookies_path: Path | None = None,
) -> tuple[str, Path]:
    out_template = str(out_dir / "source.%(ext)s")
    cmd = [
        _find_yt_dlp(),
        "--no-playlist",
        "--merge-output-format",
        "mp4",
        "-f",
        "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[ext=mp4]/best",
        "--print",
        "after_move:title",
        "--print",
        "after_move:filepath",
        "-o",
        out_template,
    ]
    if proxy_url:
        cmd.extend(["--proxy", proxy_url])
    if cookies_path and cookies_path.exists():
        cmd.extend(["--cookies", str(cookies_path)])
    cmd.append(url)

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "yt-dlp is not installed on this machine. Run 'pip install -r backend/requirements.txt' or upload the video file directly."
        ) from exc
    if res.returncode != 0:
        err_kind = _classify_yt_dlp_error(res.stderr)
        low_err = res.stderr.lower()
        msg = res.stderr.strip().splitlines()[-1] if res.stderr.strip() else "Video download failed."
        if err_kind == "geo_blocked":
            raise GeoRestrictionError(msg)
        if err_kind == "bot_or_auth":
            raise BotChallengeError(msg)
        if proxy_url and any(k in low_err for k in ("proxy", "socks", "tunnel", "connection refused", "timed out")):
            raise RuntimeError(
                "Could not connect through the configured proxy. Check your proxy URL in API Keys & Geo-Proxy, or upload the video file directly."
            )
        raise RuntimeError(msg)

    lines = [ln.strip() for ln in res.stdout.strip().splitlines() if ln.strip()]
    if len(lines) >= 2:
        title, filepath = lines[-2], Path(lines[-1])
    else:
        candidates = sorted(out_dir.glob("source.*"))
        if not candidates:
            raise RuntimeError("yt-dlp completed but no output file was found.")
        filepath = candidates[0]
        title = filepath.stem
    return title, filepath


def download_from_url(
    url: str,
    out_dir: Path,
    proxy_url: str | None = None,
    always_use_proxy: bool = False,
    cookies_path: Path | None = None,
) -> IngestResult:
    """Download video/audio via yt-dlp with automatic proxy fallback on geo-blocks."""
    if always_use_proxy and proxy_url:
        title, path = _run_yt_dlp(url, out_dir, proxy_url=proxy_url, cookies_path=cookies_path)
        return IngestResult(title=title, media_path=path, proxy_used=True)

    try:
        title, path = _run_yt_dlp(url, out_dir, proxy_url=None, cookies_path=cookies_path)
        return IngestResult(title=title, media_path=path, proxy_used=False)
    except GeoRestrictionError:
        if proxy_url:
            title, path = _run_yt_dlp(url, out_dir, proxy_url=proxy_url, cookies_path=cookies_path)
            return IngestResult(title=title, media_path=path, proxy_used=True)
        raise
