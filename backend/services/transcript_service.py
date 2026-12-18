"""Transcript fetching via the Monid free YouTube Transcript API.

Replaces the previous home-worker / youtube-transcript-api path: the backend
now calls Monid's free endpoint (``maxCost: 0``) directly over HTTPS, which
works from cloud IPs where YouTube blocks caption fetches. The API key is
read from ``MONID_API_KEY`` at call time and is never hardcoded.

Neon cache lookup and pasted transcripts are handled in main.py around
fetch_transcript(); the existing Neon cache stores plain transcript lines,
while TranscriptResult preserves the full text, language, and timestamped
segments returned by Monid for the current request.
"""

import logging
import os
import re
from dataclasses import dataclass, field
from typing import List
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

MONID_API_URL = "https://api.monid.ai/v1/run"
MONID_PROVIDER = "sft"
MONID_ENDPOINT = "/free/youtube/transcript"
MONID_TIMEOUT_SECONDS = 30.0
# Separate connect/write/pool deadlines so a hung connection attempt fails
# fast while allowing Monid up to 30s to generate the transcript response.
MONID_TIMEOUT = httpx.Timeout(
    connect=5.0, read=MONID_TIMEOUT_SECONDS, write=10.0, pool=5.0
)

_VIDEO_ID_RE = re.compile(r"^[0-9A-Za-z_-]{11}$")
_TIMESTAMP_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\b")
_BRACKET_RE = re.compile(r"\[.*?\]")


class TranscriptUnavailable(RuntimeError):
    """Monid could not provide a transcript for this video (missing key,
    unreachable/erroring, incomplete or invalid response, or no captions).
    Internal detail stays in logs; callers map this to a friendly message."""


class TranscriptTimeout(RuntimeError):
    """The Monid request timed out. Callers map this to a friendly retry message."""


@dataclass(frozen=True)
class TranscriptSegment:
    start_ms: int
    duration_ms: int
    text: str


@dataclass
class TranscriptResult:
    video_id: str
    language: str
    text: str
    segments: List[TranscriptSegment] = field(default_factory=list)

    @property
    def lines(self) -> List[str]:
        """Plain transcript lines for the flashcard pipeline and Neon cache:
        one cleaned line per segment, falling back to the full text lines."""
        if self.segments:
            return [segment.text for segment in self.segments if segment.text]
        cleaned = [
            _clean_text(line) for line in (self.text or "").splitlines()
        ]
        cleaned = [line for line in cleaned if line]
        return cleaned or ([self.text.strip()] if self.text.strip() else [])


def _clean_text(text: str) -> str:
    """Strip bracketed sound effects like [Music]."""
    return _BRACKET_RE.sub("", text or "").strip()


def _coerce_ms(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        try:
            return max(0, int(float(value)))
        except (TypeError, ValueError, OverflowError):
            return 0


class YouTubeTranscriptService:
    def __init__(self, client: httpx.AsyncClient | None = None):
        # The HTTP client is reused across calls (connections stay pooled)
        # instead of creating a new client per request. It is created lazily
        # on first use so constructing the service needs no running event
        # loop. An injected client is used as-is and left open (the caller
        # owns it); clients created here are closed by aclose().
        self._client = client
        self._owns_client = client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # Explicit pooling bounds for the reused client: keep a few
            # connections warm for repeat Monid calls without unbounded growth.
            self._client = httpx.AsyncClient(
                timeout=MONID_TIMEOUT,
                limits=httpx.Limits(
                    max_connections=20, max_keepalive_connections=10
                ),
            )
        return self._client

    async def aclose(self) -> None:
        """Close the owned HTTP client (idempotent). Call at shutdown."""
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None

    async def __aenter__(self) -> "YouTubeTranscriptService":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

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

    @classmethod
    def resolve_video_id(cls, video_id_or_url: str) -> str:
        """Accept a bare 11-character video ID or a full YouTube URL."""
        value = (video_id_or_url or "").strip()
        if _VIDEO_ID_RE.match(value):
            return value
        return cls.extract_video_id(value)

    @staticmethod
    def clean_lines(lines: List[str]) -> List[str]:
        """Strip bracketed sound effects like [Music] and drop empty lines."""
        cleaned_lines = []
        for line in lines or []:
            clean_text = _clean_text(line or "")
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

    async def fetch_transcript(
        self, video_id_or_url: str, languages: List[str] | None = None
    ) -> TranscriptResult:
        """Fetch a transcript from Monid's free YouTube transcript endpoint.

        ``languages`` is accepted for compatibility with the previous worker
        signature; the free Monid endpoint takes only the video URL, selects
        the transcript language itself, and reports it as
        ``output.language`` on the result.

        Raises:
            ValueError: invalid YouTube URL / video ID.
            RuntimeError: MONID_API_KEY missing, Monid unreachable or
                erroring, the execution did not complete (status is not
                COMPLETED) / returned an invalid payload, or Monid completed
                but no transcript text is available for this video (never
                returns an empty transcript). Messages are user-facing
                retry guidance; there is no manual-paste fallback.
        """
        # ``languages`` is intentionally unused: see docstring above.
        del languages

        video_id = self.resolve_video_id(video_id_or_url)
        api_key = (os.getenv("MONID_API_KEY") or "").strip()
        if not api_key:
            raise TranscriptUnavailable(
                "MONID_API_KEY is not configured. "
                "Set it in backend/.env to fetch transcripts automatically."
            )

        body = {
            "provider": MONID_PROVIDER,
            "endpoint": MONID_ENDPOINT,
            "maxCost": 0,
            "input": {
                "body": {
                    "video": f"https://www.youtube.com/watch?v={video_id}",
                }
            },
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            client = self._get_client()
            response = await client.post(
                MONID_API_URL, json=body, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise TranscriptTimeout(
                "Monid transcript service timed out. Please try again."
            ) from exc
        except httpx.HTTPError as exc:
            raise TranscriptUnavailable(
                "Monid transcript service is unreachable. Please try again."
            ) from exc

        if response.status_code == 404:
            raise TranscriptUnavailable(
                self._response_message(
                    response, "No transcript is available for this video."
                )
            )
        if response.status_code in (401, 403):
            logger.warning(
                "Monid rejected transcript request for video %s (HTTP %s)",
                video_id,
                response.status_code,
            )
            raise TranscriptUnavailable(
                f"Monid rejected the transcript request (HTTP {response.status_code}). "
                "Check that MONID_API_KEY is valid."
            )
        if response.status_code != 200:
            logger.warning(
                "Monid transcript request failed for video %s (HTTP %s)",
                video_id,
                response.status_code,
            )
            detail = self._response_message(response, "")
            suffix = f" {detail}" if detail else ""
            raise TranscriptUnavailable(
                f"Monid transcript service returned HTTP {response.status_code}.{suffix} Please try again."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise TranscriptUnavailable("Monid returned invalid data. Please try again.") from exc
        if not isinstance(payload, dict):
            raise TranscriptUnavailable("Monid returned an invalid response. Please try again.")

        execution_status = payload.get("status")
        if execution_status != "COMPLETED":
            detail = self._extract_message(payload)
            suffix = f" {detail}" if detail else ""
            raise TranscriptUnavailable(
                "Monid transcript execution did not complete "
                f"(status: {execution_status!r}).{suffix} Please try again."
            )

        output = payload.get("output")
        if not isinstance(output, dict):
            raise TranscriptUnavailable("Monid returned an invalid response (missing output). Please try again.")

        segments: List[TranscriptSegment] = []
        raw_segments = output.get("segments")
        if isinstance(raw_segments, list):
            for raw in raw_segments:
                if not isinstance(raw, dict):
                    continue
                text = _clean_text(str(raw.get("text") or ""))
                if not text:
                    continue
                segments.append(
                    TranscriptSegment(
                        start_ms=_coerce_ms(raw.get("startMs")),
                        duration_ms=_coerce_ms(raw.get("durationMs")),
                        text=text,
                    )
                )

        full_text = str(output.get("text") or "").strip()
        if not full_text and segments:
            full_text = " ".join(segment.text for segment in segments)
        if not full_text:
            raise TranscriptUnavailable("No transcript is available for this video.")

        language = str(output.get("language") or "").strip()
        output_video_id = str(output.get("videoId") or "").strip()
        if _VIDEO_ID_RE.match(output_video_id):
            if output_video_id != video_id:
                logger.warning(
                    "Monid returned videoId %s for requested video %s",
                    output_video_id,
                    video_id,
                )
            result_video_id = output_video_id
        else:
            result_video_id = video_id

        result = TranscriptResult(
            video_id=result_video_id,
            language=language,
            text=full_text,
            segments=segments,
        )
        if not result.lines:
            raise TranscriptUnavailable("No transcript is available for this video.")

        logger.info(
            "Fetched transcript via Monid for video %s (language=%r, segments=%d, chars=%d)",
            result.video_id,
            result.language,
            len(result.segments),
            len(result.text),
        )
        return result

    async def fetch_transcript_lines(
        self, video_id_or_url: str, languages: List[str] | None = None
    ) -> List[str]:
        """Transcript lines only, for callers that only need plain lines."""
        result = await self.fetch_transcript(video_id_or_url, languages)
        return result.lines

    async def fetch_from_worker(
        self, video_id: str, languages: List[str] | None = None
    ) -> List[str]:
        """Backward-compatible alias: transcripts now come from Monid.

        Kept so existing callers/tests using the old worker method name keep
        working; new code should call fetch_transcript() directly.
        """
        return await self.fetch_transcript_lines(video_id, languages)

    @staticmethod
    def _extract_message(payload) -> str:
        """Best-effort user-facing message from a Monid payload/response body."""
        if not isinstance(payload, dict):
            return ""
        detail = payload.get("detail")
        if isinstance(detail, dict):
            message = detail.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()[:200]
        for key in ("message", "error", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
        return ""

    @classmethod
    def _response_message(cls, response: httpx.Response, default: str) -> str:
        try:
            payload = response.json()
        except (ValueError, AttributeError):
            return default
        return cls._extract_message(payload) or default
