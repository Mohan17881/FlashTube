import os
import re
import asyncio
from typing import List
from urllib.parse import urlparse
from youtube_transcript_api import IpBlocked, RequestBlocked, YouTubeTranscriptApi
from youtube_transcript_api._errors import TranscriptsDisabled, NoTranscriptFound, VideoUnavailable

try:
    from youtube_transcript_api.proxies import GenericProxyConfig
except ImportError:  # Fallback for versions exporting it at the top level
    from youtube_transcript_api import GenericProxyConfig  # type: ignore[attr-defined]


class YouTubeTranscriptService:
    def __init__(self):
        proxy_url = os.getenv("TRANSCRIPT_PROXY_URL")
        if proxy_url:
            self.ytt_api = YouTubeTranscriptApi(
                proxy_config=GenericProxyConfig(http_url=proxy_url, https_url=proxy_url)
            )
        else:
            self.ytt_api = YouTubeTranscriptApi()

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

    def _fetch_sync(self, video_id: str, languages: List[str]) -> List[str]:
        """Synchronous helper that fetches and cleans transcript snippets."""
        try:
            fetched = self.ytt_api.fetch(video_id, languages=languages)
        except TranscriptsDisabled:
            raise RuntimeError("Subtitles are disabled for this video.")
        except NoTranscriptFound:
            raise RuntimeError(f"No transcript found in languages: {languages}")
        except VideoUnavailable:
            raise RuntimeError("This YouTube video is unavailable or private.")
        except (RequestBlocked, IpBlocked) as exc:
            raise RuntimeError("YouTube blocked transcript access from the cloud server IP. Configure TRANSCRIPT_PROXY_URL or try again.") from exc
        except Exception as exc:
            raise RuntimeError("YouTube blocked transcript access from the cloud server IP. Configure TRANSCRIPT_PROXY_URL or try again.") from exc

        cleaned_lines = []
        for snippet in fetched:
            # Remove bracketed sound effects like [Music] or [Applause]
            clean_text = re.sub(r"\[.*?\]", "", snippet.text).strip()
            if clean_text:
                cleaned_lines.append(clean_text)

        return cleaned_lines

    async def get_transcript_chunks(
        self, youtube_url: str, languages: List[str] = ["en", "en-US", "en-GB"]
    ) -> List[str]:
        """
        Async wrapper so blocking network calls don't freeze your FastAPI event loop.
        Returns a list of cleaned transcript strings compatible with GeminiFlashcardService.
        """
        video_id = self.extract_video_id(youtube_url)
        return await asyncio.to_thread(self._fetch_sync, video_id, languages)
