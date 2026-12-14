"""Backend tests: health, auth guards, video-ID parsing, AI fallback.

No network or database required: TestClient is used without the lifespan
context manager (so no DB pool is created), authorization failures happen
in the dependency before any DB access, and provider fallback is tested
with fake in-memory clients.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Dummy credentials so importing main never depends on a real .env.
os.environ.setdefault("GEMINI_API_KEY", "test-gemini-key")
os.environ.setdefault("NEON_AUTH_BASE_URL", "https://example.neonauth.test/neondb/auth")
os.environ.setdefault(
    "NEON_AUTH_JWKS_URL", "https://example.neonauth.test/.well-known/jwks.json"
)

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from services.ai_service import FlashcardAIService  # noqa: E402
from services.transcript_service import TranscriptBlocked, YouTubeTranscriptService  # noqa: E402

client = TestClient(main.app, raise_server_exceptions=False)
VIDEO_ID = "dQw4w9WgXcQ"


def test_health_returns_200():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_conversations_requires_auth():
    response = client.get("/api/v1/conversations")
    assert response.status_code == 401


def test_generate_requires_auth():
    response = client.post(
        "/api/v1/flashcards/generate",
        json={
            "youtube_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "card_range": "1-5",
        },
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
        f"http://youtube.com/watch?v={VIDEO_ID}&t=42s",
        f"https://youtu.be/{VIDEO_ID}",
        f"https://youtu.be/{VIDEO_ID}?si=abc123",
        f"https://www.youtube.com/shorts/{VIDEO_ID}",
        f"https://m.youtube.com/watch?v={VIDEO_ID}",
    ],
)
def test_extract_video_id_valid(url):
    service = YouTubeTranscriptService()
    assert service.extract_video_id(url) == VIDEO_ID


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a youtube url",
        "https://www.youtube.com/watch?v=short",
        "https://vimeo.com/12345678901",
    ],
)
def test_extract_video_id_invalid(url):
    service = YouTubeTranscriptService()
    with pytest.raises(ValueError):
        service.extract_video_id(url)


def test_clean_lines_strips_brackets_and_empties():
    assert YouTubeTranscriptService.clean_lines(
        ["[Music] hello ", "", "  world [Applause]", "   "]
    ) == ["hello", "world"]


def test_clean_pasted_removes_timestamps():
    pasted = (
        "0:05\n"
        "0:05 Hello there\n"
        "General Kenobi watches 1:02:03 the high ground\n"
        "[Music]\n"
        "plain line\n"
    )
    assert YouTubeTranscriptService.clean_pasted(pasted) == [
        "Hello there",
        "General Kenobi watches the high ground",
        "plain line",
    ]


def test_fetch_from_worker_blocked_when_url_unset(monkeypatch):
    monkeypatch.delenv("WORKER_URL", raising=False)
    service = YouTubeTranscriptService()
    with pytest.raises(TranscriptBlocked):
        asyncio.run(service.fetch_from_worker(VIDEO_ID, ["en"]))


def test_fetch_from_worker_blocked_on_network_error(monkeypatch):
    monkeypatch.setenv("WORKER_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("WORKER_SECRET", "test-secret")
    service = YouTubeTranscriptService()
    with pytest.raises(TranscriptBlocked):
        asyncio.run(service.fetch_from_worker(VIDEO_ID, ["en"]))


class FakeCompletions:
    def __init__(self, content=None, error=None):
        self.content = content
        self.error = error
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def _service_with_fake_providers():
    svc = FlashcardAIService.__new__(FlashcardAIService)
    gemini_fake = FakeCompletions(error=RuntimeError("429 quota exceeded"))
    groq_fake = FakeCompletions(
        content=json.dumps(
            {
                "headline": "Supervised learning uses labelled examples.",
                "points": ["Teachers provide answers.", "Models learn the mapping."],
                "tip": "Labels are the answer key.",
            }
        )
    )
    svc._providers = [
        (
            "Gemini",
            SimpleNamespace(chat=SimpleNamespace(completions=gemini_fake)),
            "gemini-2.5-flash",
        ),
        (
            "Groq",
            SimpleNamespace(chat=SimpleNamespace(completions=groq_fake)),
            "llama-3.3-70b-versatile",
        ),
    ]
    svc.client = svc._providers[0][1]
    svc.model_name = svc._providers[0][2]
    svc.base_url = "fake://test"
    return svc, gemini_fake, groq_fake


def test_gemini_failure_falls_back_to_groq():
    svc, gemini_fake, groq_fake = _service_with_fake_providers()
    result = asyncio.run(
        svc.explain_flashcard(
            question="What is supervised learning?",
            answer="Learning from labelled examples.",
            topic_tag="ML",
            video_summary="Intro to ML.",
            user_prompt="Explain simply.",
        )
    )
    assert result.headline == "Supervised learning uses labelled examples."
    assert result.points == ["Teachers provide answers.", "Models learn the mapping."]
    assert result.tip == "Labels are the answer key."
    assert len(gemini_fake.calls) == 1
    assert gemini_fake.calls[0]["response_format"] == {"type": "json_object"}
    assert len(groq_fake.calls) == 1
    assert groq_fake.calls[0]["model"] == "llama-3.3-70b-versatile"
    assert groq_fake.calls[0]["response_format"] == {"type": "json_object"}


def test_groq_fallback_truncates_long_input():
    svc, _, groq_fake = _service_with_fake_providers()
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "x" * 50000},
    ]
    data = asyncio.run(svc._ask_json(messages, temperature=0.5))
    assert data["headline"] == "Supervised learning uses labelled examples."
    sent = groq_fake.calls[0]["messages"][1]["content"]
    assert len(sent) == 24000
