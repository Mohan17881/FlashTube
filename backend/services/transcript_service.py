"""Transcript fetching via the home transcript worker.

YouTube blocks cloud IPs (e.g. Railway), so this service no longer calls
youtube-transcript-api directly. Instead it asks a small worker running on
a non-cloud IP (see worker/) over HTTP. Neon cache lookup and pasted
transcripts are handled in main.py around fetch_from_worker().
"""

import os
import re
from typing import List
from urllib.parse import urlparse

import httpx


class TranscriptBlocked(Exception):
    """The worker could not provide a transcript (not configured, unreachable,
    or YouTube blocked it). The caller should offer the paste fallback."""


_TIMESTAMP_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\b")


class YouTubeTranscriptService:
    @staticmethod
    def extract_video_id(url: str) -> str:
        """Extracts the 11-character YouTube video ID from standard, short, or embed URLs."""
        host = urlparse(url).netloc.lower().split("@")[-1].split(":")[0]
        if host and host != "youtu.be" and host != "youtube.com" and not host.endswith(".youtube.com"):
            raise ValueError(f"Invalid YouTube URL: {url}")
        pattern = r"(?:v=|\/|youtu\.be\/)([0-9A-Za-z_-]{11})(?:[&?\/]|$)"
        match = re.search(pattern, url)
        if not match:
            raise ValueError(f"Invalid YouTube URL: {url}")
        return match.group(1)

    @staticmethod
    def clean_lines(lines: List[str]) -> List[str]:
        """Strip bracketed sound effects like [Music] and drop empty lines."""
        cleaned_lines = []
        for line in lines or []:
            clean_text = re.sub(r"\[.*?\]", "", line or "").strip()
            if clean_text:
                cleaned_lines.append(clean_text)
        return cleaned_lines

    @classmethod
    def clean_pasted(cls, text: str) -> List[str]:
        """Clean user-pasted transcript text: remove timestamp-only lines and
        inline timestamps (0:05, 1:02:03), then apply clean_lines()."""
        stripped = [
            " ".join(_TIMESTAMP_RE.sub(" ", line).split())
            for line in (text or "").splitlines()
        ]
        return cls.clean_lines(stripped)

    async def fetch_from_worker(
        self, video_id: str, languages: List[str]
    ) -> List[str]:
        """GET {WORKER_URL}/transcript/{video_id} from the home worker.

        Raises TranscriptBlocked when the worker is not configured, is
        unreachable, returns an unexpected status, or returns no lines.
        Raises RuntimeError with the worker's message on 404 (e.g.
        subtitles disabled / no transcript / video unavailable).
        """
        worker_url = (os.getenv("WORKER_URL") or "").strip().rstrip("/")
        if not worker_url:
            raise TranscriptBlocked("WORKER_URL is not configured.")
        worker_secret = os.getenv("WORKER_SECRET") or ""

        try:
            async with httpx.AsyncClient(timeout=25) as client:
                response = await client.get(
                    f"{worker_url}/transcript/{video_id}",
                    params={"lang": languages},
                    headers={"x-secret": worker_secret},
                )
        except httpx.HTTPError as exc:
            raise TranscriptBlocked("Transcript worker is unreachable.") from exc

        if response.status_code == 404:
            raise RuntimeError(self._detail_message(response))

        if response.status_code != 200:
            raise TranscriptBlocked(
                f"Transcript worker returned status {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise TranscriptBlocked("Transcript worker returned invalid data.") from exc

        raw_lines = payload.get("lines") if isinstance(payload, dict) else None
        cleaned = self.clean_lines(raw_lines or [])
        if not cleaned:
            raise TranscriptBlocked("Transcript worker returned no transcript lines.")
        return cleaned

    @staticmethod
    def _detail_message(response: httpx.Response) -> str:
        """Extract a user-facing message from a worker error response."""
        try:
            payload = response.json()
        except ValueError:
            payload = None
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, dict):
            message = detail.get("message")
            if isinstance(message, str) and message.strip():
                return message
        if isinstance(detail, str) and detail.strip():
            return detail
        return "No transcript is available for this video."
