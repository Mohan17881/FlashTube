"""Backend tests: health, auth guards, video-ID parsing, AI fallback.

No network or database required: TestClient is used without the lifespan
context manager (so no DB pool is created), authorization failures happen
in the dependency before any DB access, and provider fallback is tested
with fake in-memory clients.
"""

import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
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
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from services.ai_service import FlashcardAIService  # noqa: E402
import services.transcript_service as transcript_module  # noqa: E402
from services.transcript_service import YouTubeTranscriptService  # noqa: E402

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


class _FakeMonidResponse:
    def __init__(self, status_code=200, payload=None, json_error=False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("No JSON object could be decoded")
        return self._payload


class _FakeMonidClient:
    """Captures the last request; class attributes configure the canned reply."""

    payload = None
    status_code = 200
    error = None
    json_error = False
    last_url = None
    last_json = None
    last_headers = None
    constructions = 0
    posts = 0
    closed = False
    last_instance = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        type(self).constructions += 1
        type(self).last_instance = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aclose(self):
        type(self).closed = True

    async def post(self, url, json=None, headers=None):
        type(self).posts += 1
        type(self).last_url = url
        type(self).last_json = json
        type(self).last_headers = headers
        if type(self).error:
            raise type(self).error
        return _FakeMonidResponse(
            type(self).status_code, type(self).payload, type(self).json_error
        )


def _install_fake_monid(monkeypatch, payload, status_code=200, error=None, json_error=False):
    _FakeMonidClient.payload = payload
    _FakeMonidClient.status_code = status_code
    _FakeMonidClient.error = error
    _FakeMonidClient.json_error = json_error
    _FakeMonidClient.last_url = None
    _FakeMonidClient.last_json = None
    _FakeMonidClient.last_headers = None
    _FakeMonidClient.constructions = 0
    _FakeMonidClient.posts = 0
    _FakeMonidClient.closed = False
    _FakeMonidClient.last_instance = None
    monkeypatch.setattr(httpx, "AsyncClient", _FakeMonidClient)


def _monid_success_payload():
    return {
        "status": "COMPLETED",
        "provider": "sft",
        "endpoint": "/free/youtube/transcript",
        "cost": {"value": 0, "currency": "USD"},
        "output": {
            "videoId": VIDEO_ID,
            "language": "en",
            "text": "Hello from Monid. Second segment here.",
            "segments": [
                {"startMs": 960, "durationMs": 4480, "text": "Hello from Monid."},
                {"startMs": 5440, "durationMs": 2000, "text": "Second segment here."},
                {"startMs": 7440, "durationMs": 1000, "text": "[Music]"},
            ],
        },
    }


def test_fetch_transcript_blocked_when_api_key_unset(monkeypatch):
    monkeypatch.delenv("MONID_API_KEY", raising=False)
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError, match="MONID_API_KEY"):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_success_parses_monid_response(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())
    service = YouTubeTranscriptService()
    result = asyncio.run(
        service.fetch_transcript(f"https://www.youtube.com/watch?v={VIDEO_ID}", ["en"])
    )
    assert result.video_id == VIDEO_ID
    assert result.language == "en"
    assert result.text == "Hello from Monid. Second segment here."
    assert [(s.start_ms, s.duration_ms, s.text) for s in result.segments] == [
        (960, 4480, "Hello from Monid."),
        (5440, 2000, "Second segment here."),
    ]
    assert result.lines == ["Hello from Monid.", "Second segment here."]
    # Request contract: free endpoint, `video` field (not `url`), bearer auth.
    assert _FakeMonidClient.last_url == "https://api.monid.ai/v1/run"
    assert _FakeMonidClient.last_url == transcript_module.MONID_API_URL
    assert _FakeMonidClient.last_json == {
        "provider": "sft",
        "endpoint": "/free/youtube/transcript",
        "maxCost": 0,
        "input": {"body": {"video": f"https://www.youtube.com/watch?v={VIDEO_ID}"}},
    }
    assert "url" not in _FakeMonidClient.last_json["input"]["body"]
    assert _FakeMonidClient.last_headers["Authorization"] == "Bearer test-monid-key"
    assert _FakeMonidClient.last_headers["Content-Type"] == "application/json"


def test_fetch_transcript_accepts_bare_video_id(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())
    service = YouTubeTranscriptService()
    result = asyncio.run(service.fetch_transcript(VIDEO_ID))
    assert result.video_id == VIDEO_ID
    assert _FakeMonidClient.last_json["input"]["body"]["video"] == (
        f"https://www.youtube.com/watch?v={VIDEO_ID}"
    )


def test_fetch_transcript_http_error_is_blocked(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, {"message": "boom"}, status_code=500)
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError, match="500"):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_auth_error_mentions_key(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "bad-key")
    _install_fake_monid(monkeypatch, {"message": "unauthorized"}, status_code=401)
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError, match="MONID_API_KEY"):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_incomplete_execution_is_blocked(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, {"status": "FAILED", "error": "no captions"})
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError, match="FAILED"):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_empty_output_is_unavailable_not_empty(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(
        monkeypatch,
        {
            "status": "COMPLETED",
            "output": {"videoId": VIDEO_ID, "language": "en", "text": "", "segments": []},
        },
    )
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError, match="No transcript"):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_network_error_is_blocked(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    error = httpx.ConnectError(
        "connection refused",
        request=httpx.Request("POST", "https://api.monid.ai/v1/run"),
    )
    _install_fake_monid(monkeypatch, None, error=error)
    service = YouTubeTranscriptService()
    with pytest.raises(RuntimeError):
        asyncio.run(service.fetch_transcript(VIDEO_ID, ["en"]))


def test_fetch_transcript_reuses_http_client_and_closes(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())
    service = YouTubeTranscriptService()

    async def fetch_twice_then_close():
        first = await service.fetch_transcript(VIDEO_ID, ["en"])
        second = await service.fetch_transcript(VIDEO_ID, ["en"])
        await service.aclose()
        return first, second

    first, second = asyncio.run(fetch_twice_then_close())
    expected = ["Hello from Monid.", "Second segment here."]
    assert first.lines == expected
    assert second.lines == expected
    # One lazily-created client (with explicit timeouts) serves both calls
    # and is closed by aclose().
    assert _FakeMonidClient.constructions == 1
    assert _FakeMonidClient.posts == 2
    assert isinstance(
        _FakeMonidClient.last_instance.kwargs.get("timeout"), httpx.Timeout
    )
    assert _FakeMonidClient.closed is True


def test_fetch_from_worker_alias_returns_monid_lines(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())
    service = YouTubeTranscriptService()
    lines = asyncio.run(service.fetch_from_worker(VIDEO_ID, ["en"]))
    assert lines == ["Hello from Monid.", "Second segment here."]


class _FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeConn:
    """In-memory generation_attempts ledger behind pool.acquire()."""

    def __init__(self, pool):
        self.pool = pool

    def transaction(self):
        return _FakeTransaction()

    def _active(self, user_id):
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=30)
        return [t for u, t in self.pool.attempts if u == user_id and t > cutoff]

    async def execute(self, sql, *args):
        if "INSERT INTO public.generation_attempts" in sql:
            self.pool.attempts.append((args[0], datetime.now(timezone.utc)))
        if "pg_advisory_unlock" in sql:
            self.pool.locks.discard(args[0])
        return "OK"

    async def fetchval(self, sql, *args):
        if "pg_try_advisory_lock" in sql:
            if args[0] in self.pool.locks:
                return False
            self.pool.locks.add(args[0])
            return True
        active = self._active(args[0])
        if "count(*)" in sql:
            return len(active)
        if "min(created_at)" in sql:
            if not active:
                return 0
            retry = (min(active) + timedelta(minutes=30) - datetime.now(timezone.utc)).total_seconds()
            return max(1, int(retry) + 1)
        return None


class _FakeAcquire:
    def __init__(self, pool):
        self.pool = pool

    async def __aenter__(self):
        return _FakeConn(self.pool)

    async def __aexit__(self, *exc):
        return False


class _FakePool:
    """Conversation inserts return a canned row; attempts ledger in-memory."""

    def __init__(self):
        self.puts = []
        self.attempts = []
        self.transcripts = {}
        self.locks = set()

    def acquire(self):
        return _FakeAcquire(self)

    async def fetchrow(self, sql, *args):
        if "transcript_cache" in sql:
            row = self.transcripts.get(args[0])
            if row is None:
                return None
            return {
                "transcript": row["transcript"],
                "segments": row["segments"],
                "is_current": bool(
                    row["transcript"]
                    and row["expires_at"] > datetime.now(timezone.utc)
                ),
            }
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
        if "INSERT INTO public.transcript_cache" in sql:
            video_id, transcript, segments, language = args
            self.transcripts[video_id] = {
                "transcript": transcript,
                "segments": segments,
                "language": language,
                "expires_at": datetime.now(timezone.utc) + timedelta(days=7),
            }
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
    monkeypatch.delenv("MONID_API_KEY", raising=False)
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


def test_generate_plain_url_without_paste_is_unavailable_not_too_short(fake_generate_backend):
    pool, ai = fake_generate_backend
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "TRANSCRIPT_UNAVAILABLE"
    assert detail["message"] == "Couldn't retrieve this video's transcript. Try another video."
    assert "paste" not in detail["message"].lower()
    assert ai.calls == 0
    assert pool.transcripts == {}  # failed retrieval is never cached


def test_generate_ignores_url_sent_as_pasted_transcript(fake_generate_backend):
    pool, ai = fake_generate_backend
    url = f"https://www.youtube.com/watch?v={VIDEO_ID}"
    response = client.post(
        "/api/v1/flashcards/generate",
        json=_generate_payload(pasted_transcript=f"  {url}  "),
    )
    # A URL in the paste field is ignored, so this falls through to the
    # (unconfigured) Monid API instead of failing as TRANSCRIPT_TOO_SHORT.
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "TRANSCRIPT_UNAVAILABLE"
    assert ai.calls == 0
    assert pool.puts == []


def test_generate_pasted_single_paragraph_word_count(fake_generate_backend):
    _, ai = fake_generate_backend
    pasted = " ".join(["word"] * 60)
    response = client.post(
        "/api/v1/flashcards/generate",
        json=_generate_payload(pasted_transcript=pasted),
    )
    assert response.status_code == 201
    assert ai.calls == 1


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


def test_generate_via_monid_without_paste(fake_generate_backend, monkeypatch):
    pool, ai = fake_generate_backend
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert ai.calls == 1
    assert len(pool.attempts) == 1
    stored = pool.transcripts[VIDEO_ID]
    assert stored["transcript"] == "Hello from Monid. Second segment here."
    assert stored["language"] == "en"
    assert len(stored["segments"]) == 2
    assert stored["expires_at"] > datetime.now(timezone.utc)


OTHER_VIDEO_ID = "9bZKP7q19f0"


def test_transcript_cache_hit_same_and_other_user_skips_monid(fake_generate_backend, monkeypatch):
    pool, ai = fake_generate_backend
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())

    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert _FakeMonidClient.posts == 1
    assert ai.calls == 1

    # Same user again: cache hit, no new Monid call, AI still runs fresh.
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert _FakeMonidClient.posts == 1
    assert ai.calls == 2

    # Different user: global cache hit, still no Monid call, fresh AI run.
    async def other_user():
        return "other-user"

    main.app.dependency_overrides[main.get_current_user] = other_user
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert _FakeMonidClient.posts == 1
    assert ai.calls == 3
    assert len([a for a in pool.attempts if a[0] == "other-user"]) == 1


def test_transcript_cache_different_video_calls_monid_again(fake_generate_backend, monkeypatch):
    pool, ai = fake_generate_backend
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())

    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    response = client.post(
        "/api/v1/flashcards/generate",
        json={
            "youtube_url": f"https://www.youtube.com/watch?v={OTHER_VIDEO_ID}",
            "card_range": "1-5",
        },
    )
    assert response.status_code == 201
    assert _FakeMonidClient.posts == 2
    assert set(pool.transcripts) == {VIDEO_ID, OTHER_VIDEO_ID}
    assert ai.calls == 2


def test_transcript_cache_expired_entry_refreshes(fake_generate_backend, monkeypatch):
    pool, ai = fake_generate_backend
    pool.transcripts[VIDEO_ID] = {
        "transcript": "stale transcript",
        "segments": None,
        "language": "en",
        "expires_at": datetime.now(timezone.utc) - timedelta(minutes=1),
    }
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())

    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert _FakeMonidClient.posts == 1
    assert pool.transcripts[VIDEO_ID]["transcript"] == (
        "Hello from Monid. Second segment here."
    )
    assert pool.transcripts[VIDEO_ID]["expires_at"] > datetime.now(timezone.utc)


def test_transcript_cache_hit_still_consumes_rate_limit(fake_generate_backend):
    pool, ai = fake_generate_backend
    pool.transcripts[VIDEO_ID] = {
        "transcript": "cached transcript text",
        "segments": [
            {"startMs": 0, "durationMs": 1000, "text": "cached transcript text"}
        ],
        "language": "en",
        "expires_at": datetime.now(timezone.utc) + timedelta(days=7),
    }
    # No MONID_API_KEY (fixture unsets it): hits must not need Monid, yet
    # each hit still consumes one of the 5 attempts; the 6th is limited
    # before the cache is even consulted.
    for _ in range(5):
        response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
        assert response.status_code == 201
    assert ai.calls == 5
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "RATE_LIMITED"
    assert len(pool.attempts) == 5
    assert ai.calls == 5


def test_transcript_cache_logging_events(fake_generate_backend, monkeypatch, caplog):
    pool, ai = fake_generate_backend
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())

    with caplog.at_level(logging.INFO, logger="main"):
        response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert "CACHE_MISS" in caplog.text
    assert "MONID_FETCH" in caplog.text
    assert "CACHE_STORE" in caplog.text
    assert f"video_id={VIDEO_ID}" in caplog.text
    assert "correlation_id=" in caplog.text
    assert "duration_ms=" in caplog.text
    assert "Hello from Monid" not in caplog.text  # never log transcript content

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="main"):
        response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert "CACHE_HIT" in caplog.text
    assert "CACHE_MISS" not in caplog.text
    assert "MONID_FETCH" not in caplog.text

    pool.transcripts[VIDEO_ID]["expires_at"] = datetime.now(timezone.utc) - timedelta(minutes=1)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="main"):
        response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 201
    assert "CACHE_EXPIRED" in caplog.text
    assert "MONID_FETCH" in caplog.text


def test_concurrent_cache_miss_single_monid_call(monkeypatch, caplog):
    pool = _FakePool()
    monkeypatch.setattr(main, "db_pool", pool)
    calls = {"n": 0}

    async def fake_fetch(video_id, languages=None):
        calls["n"] += 1
        await asyncio.sleep(0.25)
        return transcript_module.TranscriptResult(
            video_id=video_id,
            language="en",
            text="Concurrent transcript.",
            segments=[
                transcript_module.TranscriptSegment(
                    start_ms=0, duration_ms=1000, text="Concurrent transcript."
                )
            ],
        )

    service = YouTubeTranscriptService()
    monkeypatch.setattr(service, "fetch_transcript", fake_fetch)
    monkeypatch.setattr(main, "transcript_service", service)

    async def hammer():
        return await asyncio.gather(
            *[
                main._fetch_and_cache_transcript(VIDEO_ID, ["en"])
                for _ in range(5)
            ]
        )

    with caplog.at_level(logging.INFO, logger="main"):
        results = asyncio.run(hammer())
    assert "CACHE_WAIT" in caplog.text
    assert calls["n"] == 1
    assert all(lines == ["Concurrent transcript."] for lines in results)
    assert pool.transcripts[VIDEO_ID]["transcript"] == "Concurrent transcript."


def test_rate_limit_sixth_attempt_rejected_and_not_counted(fake_generate_backend):
    pool, ai = fake_generate_backend
    # MONID_API_KEY is unset by the fixture, so accepted attempts fail at
    # transcript extraction (422) — proving attempts count before Monid/AI
    # and even when later stages fail.
    for _ in range(5):
        response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
        assert response.status_code == 422
    assert len(pool.attempts) == 5

    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert detail["code"] == "RATE_LIMITED"
    assert detail["message"] == "You've reached your generation limit. Please try again later."
    assert isinstance(detail["retry_after_seconds"], int)
    assert 1 <= detail["retry_after_seconds"] <= 1800
    # Rejected request consumed no quota and never reached Monid/AI.
    assert len(pool.attempts) == 5
    assert ai.calls == 0


def test_generate_invalid_url_friendly_and_no_quota_consumed(fake_generate_backend):
    pool, ai = fake_generate_backend
    response = client.post(
        "/api/v1/flashcards/generate",
        json={
            "youtube_url": f"https://example.com/watch?v={VIDEO_ID}",
            "card_range": "1-5",
        },
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "INVALID_URL"
    assert detail["message"] == "Please enter a valid YouTube video URL."
    assert pool.attempts == []
    assert ai.calls == 0


def test_generate_transcript_timeout_friendly(fake_generate_backend, monkeypatch):
    _, ai = fake_generate_backend

    async def timeout_fetch(*args, **kwargs):
        raise transcript_module.TranscriptTimeout("Monid transcript service timed out.")

    monkeypatch.setattr(main.transcript_service, "fetch_transcript", timeout_fetch)
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "TRANSCRIPT_TIMEOUT"
    assert detail["message"] == "Couldn't retrieve the transcript. Please try again."
    assert "Monid" not in response.text
    assert ai.calls == 0


def test_generate_ai_failure_never_leaks_provider_details(fake_generate_backend, monkeypatch):
    _, ai = fake_generate_backend
    monkeypatch.setenv("MONID_API_KEY", "test-monid-key")
    _install_fake_monid(monkeypatch, _monid_success_payload())

    async def failing_ai(chunks, card_range="1-10"):
        raise RuntimeError("Gemini secret-provider-detail blew up")

    monkeypatch.setattr(ai, "generate_flashcards", failing_ai)
    response = client.post("/api/v1/flashcards/generate", json=_generate_payload())
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "AI_GENERATION_FAILED"
    assert detail["message"] == "Couldn't generate your content right now. Please try again."
    assert "Gemini" not in response.text
    assert "secret" not in response.text


def test_rate_limit_five_then_429_and_independent_user(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(main, "db_pool", pool)
    for _ in range(5):
        asyncio.run(main._check_and_record_attempt("user-a"))
    assert len(pool.attempts) == 5

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(main._check_and_record_attempt("user-a"))
    assert exc_info.value.status_code == 429
    detail = exc_info.value.detail
    assert detail["code"] == "RATE_LIMITED"
    assert 1 <= detail["retry_after_seconds"] <= 1800
    assert len(pool.attempts) == 5  # rejected: no quota consumed

    asyncio.run(main._check_and_record_attempt("user-b"))  # independent allowance
    assert len(pool.attempts) == 6


def test_rate_limit_expired_attempts_restore_eligibility(monkeypatch):
    pool = _FakePool()
    pool.attempts = [
        ("user-a", datetime.now(timezone.utc) - timedelta(minutes=31))
        for _ in range(5)
    ]
    monkeypatch.setattr(main, "db_pool", pool)
    asyncio.run(main._check_and_record_attempt("user-a"))  # must not raise
    assert len(pool.attempts) == 6


def test_rate_limit_concurrent_requests_cannot_exceed_limit(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(main, "db_pool", pool)

    async def hammer():
        return await asyncio.gather(
            *[main._check_and_record_attempt("user-c") for _ in range(10)],
            return_exceptions=True,
        )

    results = asyncio.run(hammer())
    accepted = [r for r in results if r is None]
    rejected = [
        r for r in results
        if isinstance(r, HTTPException) and r.status_code == 429
    ]
    assert len(accepted) == 5
    assert len(rejected) == 5
    assert len(pool.attempts) == 5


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


class _StatusError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class _FlakyCompletions:
    """Raises each queued failure in turn, then returns canned content."""

    def __init__(self, failures, content):
        self.failures = list(failures)
        self.content = content
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def _service_with_fake_providers():
    svc = FlashcardAIService.__new__(FlashcardAIService)
    gemini_fake = FakeCompletions(error=RuntimeError("invalid API key"))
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
    assert len(sent) == 18000


def test_gemini_503_retries_with_backoff_then_succeeds(monkeypatch):
    svc, _, groq_fake = _service_with_fake_providers()
    flaky = _FlakyCompletions(
        [
            _StatusError("503 high demand", 503),
            _StatusError("503 high demand", 503),
        ],
        content=groq_fake.content,
    )
    svc._providers[0] = (
        "Gemini",
        SimpleNamespace(chat=SimpleNamespace(completions=flaky)),
        "gemini-2.5-flash",
    )
    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    messages = [{"role": "user", "content": "hello"}]
    data = asyncio.run(svc._ask_json(messages, temperature=0.5))
    assert data["headline"] == "Supervised learning uses labelled examples."
    assert len(flaky.calls) == 3
    assert delays == [1.0, 2.0]
    assert groq_fake.calls == []


def test_groq_413_retries_with_smaller_input(monkeypatch):
    svc, _, groq_fake = _service_with_fake_providers()
    flaky = _FlakyCompletions(
        [
            _StatusError(
                "413 Request too large on tokens per minute (TPM): Limit 8000",
                413,
            )
        ],
        content=groq_fake.content,
    )
    svc._providers[1] = (
        "Groq",
        SimpleNamespace(chat=SimpleNamespace(completions=flaky)),
        "llama-3.3-70b-versatile",
    )
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "x" * 50000},
    ]
    data = asyncio.run(svc._ask_json(messages, temperature=0.5))
    assert data["headline"] == "Supervised learning uses labelled examples."
    assert len(flaky.calls) == 2
    sent_lengths = [
        len(call["messages"][1]["content"]) for call in flaky.calls
    ]
    assert sent_lengths == [18000, 9000]
