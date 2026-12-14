"""Home transcript worker.

Runs on a non-cloud IP (a home machine) because YouTube blocks cloud
provider IPs. The Railway backend calls GET /transcript/{video_id} with
the x-secret header; this worker fetches captions with
youtube-transcript-api and returns them as plain lines.

Required env: WORKER_SECRET (must match the backend's WORKER_SECRET).
"""

import hmac
import logging
import os
from typing import List

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    NoTranscriptFound,
    TranscriptsDisabled,
    VideoUnavailable,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="FlashTube Transcript Worker")


def require_secret(x_secret: str | None = Header(default=None)) -> None:
    """401 unless x-secret matches WORKER_SECRET. Fails closed when the
    secret is not configured."""
    expected = os.getenv("WORKER_SECRET") or ""
    if not expected or not x_secret or not hmac.compare_digest(x_secret, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/transcript/{video_id}")
def get_transcript(
    video_id: str,
    lang: List[str] | None = Query(default=None),
    _auth: None = Depends(require_secret),
):
    languages = lang or ["en"]
    try:
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=languages)
    except TranscriptsDisabled as exc:
        raise HTTPException(
            status_code=404, detail="Subtitles are disabled for this video."
        ) from exc
    except NoTranscriptFound as exc:
        raise HTTPException(
            status_code=404,
            detail="No transcript is available for this video in the requested language.",
        ) from exc
    except VideoUnavailable as exc:
        raise HTTPException(
            status_code=404, detail="This video is unavailable or private."
        ) from exc
    except Exception as exc:
        # Includes RequestBlocked / IpBlocked when this IP is blocked too.
        logger.exception("Transcript fetch failed for video %s", video_id)
        raise HTTPException(
            status_code=502, detail="YouTube blocked transcript access."
        ) from exc
    return {"lines": [snippet.text for snippet in fetched]}
