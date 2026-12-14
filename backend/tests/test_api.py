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
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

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


class _FakePool:
    """Cache always misses; conversation inserts return a canned row."""

    def __init__(self):
        self.puts = []

    async def fetchrow(self, sql, *args):
        if "transcript_cache" in sql:
            return None
        return {
            "id": uuid4(),
            "title": "Test deck",
            "youtube_url": args[2],
            "video_id": args[3],
            "card_range": args[4],
            "video_summary": "Summary.",
            "flashcards": [
                {"question": "Q?", "answer": "A.", "difficulty": "easy", "topic_tag": "X"}
            ],
            "created_at": datetime.now(timezone.utc),
        }

    async def fetchval(self, sql, *args):
        return 0

    async def execute(self, sql, *args):
        self.puts.append(args)
        return "INSERT 0 1"


class _FakeAI:
    def __init__(self):
        self.calls = 0

    async def generate_flashcards(self, chunks, card_range="1-10"):
        self.calls += 1
        return {
            "video_summary": "Summary.",
            "flashcards": [
                {"question": "Q?", "answer": "A.", "difficulty": "easy", "topic_tag": "X"}
            ],
        }


@pytest.fixture
def fake_generate_backend(monkeypatch):
    monkeypatch.delenv("WORKER_URL", raising=False)
    pool = _FakePool()
    ai = _FakeAI()
    originals = (main.db_pool, main.ai_service, main.transcript_service)
    main.db_pool = pool
    main.ai_service = ai
    main.transcript_service = YouTubeTranscriptService()

    async def fake_user():
        return "test-user"

    main.app.dependency_overrides[main.get_current_user] = fake_user
    yield pool, ai
    main.db_pool, main.ai_service, main.transcript_service = originals
    main.app.dependency_overrides.pop(main.get_current_user, None)


def _generate_payload(**extra):
    return {
        "youtube_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
        "card_range": "1-5",
        **extra,
    }


def test_generate_plain_url_without_paste_is_blocked_not_too_short(fake_generate_backend):
    _, ai = fake_generate_backend
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "TRANSCRIPT_BLOCKED"
    assert ai.calls == 0


def test_generate_ignores_url_sent_as_pasted_transcript(fake_generate_backend):
    pool, ai = fake_generate_backend
    url = f"https://www.youtube.com/watch?v={VIDEO_ID}"
    response = client.post(
        "/api/v1/flashcards/generate",
        json=_generate_payload(pasted_transcript=f"  {url}  "),
    )
    # A URL in the paste field is ignored, so this falls through to the
    # (unconfigured) worker instead of failing as TRANSCRIPT_TOO_SHORT.
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "TRANSCRIPT_BLOCKED"
    assert ai.calls == 0
    assert pool.puts == []


def test_generate_pasted_single_paragraph_word_count(fake_generate_backend):
    pool, ai = fake_generate_backend
    pasted = " ".join(["word"] * 60)
    response = client.post(
        "/api/v1/flashcards/generate",
        json=_generate_payload(pasted_transcript=pasted),
    )
    assert response.status_code == 201
    assert ai.calls == 1
    assert pool.puts[0][2] == "pasted"
    assert pool.puts[0][1] == [pasted]


def test_generate_pasted_too_few_words(fake_generate_backend):
    _, ai = fake_generate_backend
    pasted = "\n".join(f"line {i} here" for i in range(6))
    response = client.post(
        "/api/v1/flashcards/generate",
        json=_generate_payload(pasted_transcript=pasted),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "TRANSCRIPT_TOO_SHORT"
    assert "50 words" in response.json()["detail"]["message"]
    assert ai.calls == 0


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
