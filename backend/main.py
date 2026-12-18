import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Literal
from urllib.parse import urlparse
from uuid import UUID, uuid4

import asyncpg
import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, HttpUrl
from jwt import PyJWKClient

from services.ai_service import FlashcardAIService
from services.transcript_service import (
    TranscriptTimeout,
    TranscriptUnavailable,
    YouTubeTranscriptService,
)

load_dotenv()
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")
NEON_AUTH_BASE_URL = os.getenv("NEON_AUTH_BASE_URL")
NEON_AUTH_JWKS_URL = os.getenv("NEON_AUTH_JWKS_URL")


def _auth_origin(base_url: str | None) -> str | None:
    if not base_url:
        return None
    parsed = urlparse(base_url)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


NEON_AUTH_ORIGIN = _auth_origin(NEON_AUTH_BASE_URL)

# 1. Initialize services once at startup
transcript_service = YouTubeTranscriptService()
ai_service = FlashcardAIService()

db_pool: asyncpg.Pool | None = None
bearer_scheme = HTTPBearer(auto_error=False)
jwks_client = PyJWKClient(NEON_AUTH_JWKS_URL) if NEON_AUTH_JWKS_URL else None


async def _init_connection(connection: asyncpg.Connection) -> None:
    await connection.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )
    await connection.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global db_pool
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing from environment variables.")
    if not NEON_AUTH_JWKS_URL or not NEON_AUTH_ORIGIN:
        raise RuntimeError(
            "NEON_AUTH_BASE_URL and NEON_AUTH_JWKS_URL are required."
        )

    db_pool = await asyncpg.create_pool(
        DATABASE_URL,
        min_size=1,
        max_size=10,
        statement_cache_size=0,
        init=_init_connection,
    )
    # Rate-limit ledger (idempotent; also in migrations/003). New table only.
    await db_pool.execute(
        """
        CREATE TABLE IF NOT EXISTS public.generation_attempts (
            user_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    await db_pool.execute(
        """
        CREATE INDEX IF NOT EXISTS generation_attempts_user_created_idx
        ON public.generation_attempts (user_id, created_at)
        """
    )
    # Global transcript cache (idempotent; also in migrations/004).
    for _ddl in (
        """
        CREATE TABLE IF NOT EXISTS public.transcript_cache (
            video_id TEXT PRIMARY KEY,
            transcript TEXT NOT NULL,
            segments JSONB,
            language TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL
        )
        """,
        "ALTER TABLE public.transcript_cache ADD COLUMN IF NOT EXISTS transcript TEXT",
        "ALTER TABLE public.transcript_cache ADD COLUMN IF NOT EXISTS segments JSONB",
        "ALTER TABLE public.transcript_cache ADD COLUMN IF NOT EXISTS language TEXT",
        "ALTER TABLE public.transcript_cache ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW()",
        "ALTER TABLE public.transcript_cache ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ",
        "UPDATE public.transcript_cache SET expires_at = COALESCE(created_at, NOW()) + interval '7 days' WHERE expires_at IS NULL",
        "UPDATE public.transcript_cache SET expires_at = NOW() WHERE transcript IS NULL OR transcript = ''",
        "ALTER TABLE public.transcript_cache ALTER COLUMN expires_at SET NOT NULL",
    ):
        await db_pool.execute(_ddl)
    try:
        yield
    finally:
        await db_pool.close()
        db_pool = None
        await transcript_service.aclose()


app = FastAPI(
    title="YouTube Flashcard Generator API",
    version="1.0.0",
    lifespan=lifespan,
)

# 2. Enable CORS so your React/Vite/Next.js frontend can make requests.
# Set ALLOWED_ORIGINS (comma-separated) in backend/.env for production,
# e.g. ALLOWED_ORIGINS=https://your-app.vercel.app,http://localhost:5173
# In production only the exact origins in ALLOWED_ORIGINS are allowed.
# Outside production (ENV != "production") any *.netlify.app subdomain is
# also allowed, which keeps preview deploys working locally.
ENV = (os.getenv("ENV") or "development").strip().lower()
ALLOWED_ORIGINS = [
    cleaned
    for origin in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173").split(",")
    if (cleaned := origin.strip().strip("\"'").strip().rstrip("/"))
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=None if ENV == "production" else r"^https://.*\.netlify\.app$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# V1 per-user generation rate limit: 5 accepted attempts per rolling
# 30 minutes, keyed by authenticated user ID (never IP). See
# _check_and_record_attempt() below.
RATE_LIMIT_MAX_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SQL = "interval '30 minutes'"


def _error_detail(code: str, message: str, **extra) -> dict:
    """Consistent structured error body: {code, message[, retry_after_seconds]}.

    Messages are user-facing; internal/provider details belong in logs only.
    """
    detail = {"code": code, "message": message}
    detail.update(extra)
    return detail


# 3. Request & Response Schemas
class GenerateRequest(BaseModel):
    youtube_url: HttpUrl = Field(..., examples=["https://youtube.com"])
    card_range: Literal["1-5", "1-10"] = "1-10"
    languages: List[str] = Field(default=["en", "en-US", "en-GB"])
    pasted_transcript: str | None = Field(default=None, max_length=200_000)


class FlashcardOut(BaseModel):
    question: str
    answer: str
    difficulty: Literal["easy", "medium", "hard"]
    topic_tag: str


class FollowUpRequest(BaseModel):
    question: str
    answer: str
    topic_tag: str = ""
    video_summary: str = ""
    user_prompt: str


class FollowUpResponse(BaseModel):
    headline: str
    points: List[str] = Field(default_factory=list)
    tip: str = ""


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    card_range: str
    created_at: datetime


class ConversationDetail(BaseModel):
    id: UUID
    title: str
    youtube_url: str
    video_id: str
    card_range: str
    video_summary: str
    flashcards: List[FlashcardOut]
    created_at: datetime


# 4. Auth dependency
def _get_pool() -> asyncpg.Pool:
    if db_pool is None:
        raise HTTPException(
            status_code=503,
            detail=_error_detail(
                "SERVICE_UNAVAILABLE", "Something went wrong. Please try again."
            ),
        )
    return db_pool


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    unauthorized = HTTPException(
        status_code=401,
        detail=_error_detail("UNAUTHENTICATED", "Please sign in to continue."),
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    if jwks_client is None:
        logger.error("Neon Auth JWKS is not configured")
        raise HTTPException(
            status_code=500,
            detail=_error_detail(
                "INTERNAL_ERROR", "Something went wrong. Please try again."
            ),
        )

    token = credentials.credentials
    try:
        signing_key = await asyncio.to_thread(
            jwks_client.get_signing_key_from_jwt, token
        )
        # Cryptographic verification only (EdDSA signature via JWKS + exp).
        # iss/aud are deliberately not matched: when Neon Auth is proxied
        # through http://localhost:5173 the JWT iss/aud claims carry that
        # origin instead of NEON_AUTH_BASE_URL, so strict string matching
        # rejects otherwise valid 200-OK tokens from /token.
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["EdDSA"],
            # Tolerate minor clock drift between Neon Auth's servers and
            # this machine so freshly minted tokens (iat slightly in the
            # future) are not rejected as immature.
            leeway=60,
            options={
                "require": ["exp", "sub"],
                "verify_aud": False,
                "verify_iss": False,
                "verify_exp": True,
            },
        )
    except jwt.PyJWTError as exc:
        print(f"[auth] JWT verification failed: {exc!r}", flush=True)
        raise unauthorized from exc
    except Exception as exc:
        print(f"[auth] JWT verification failed (unexpected): {exc!r}", flush=True)
        raise unauthorized from exc

    user_id = payload.get("sub")
    if not user_id:
        raise unauthorized
    return str(user_id)


def _build_title(video_summary: str, youtube_url: str) -> str:
    text = " ".join((video_summary or "").split())
    if text:
        first_sentence = text.split(".")[0].strip()
        if first_sentence:
            return first_sentence[:120]
    return f"Study deck for {youtube_url[:120]}"


async def _check_and_record_attempt(user_id: str) -> None:
    """Atomically enforce 5 accepted attempts per rolling 30 minutes per user.

    A per-user advisory transaction lock serializes concurrent checks for
    the same user, so parallel requests cannot both pass at the limit.
    Accepted attempts are recorded immediately (before transcript/AI work,
    so later failures still count); rejected requests insert nothing and
    consume no quota. retry_after_seconds is derived in SQL from the
    oldest attempt still inside the window.
    """
    count_sql = (
        "SELECT count(*) FROM public.generation_attempts "
        f"WHERE user_id = $1 AND created_at > now() - {RATE_LIMIT_WINDOW_SQL}"
    )
    retry_sql = (
        "SELECT GREATEST(1, CAST(CEIL(EXTRACT(EPOCH FROM "
        f"(min(created_at) + {RATE_LIMIT_WINDOW_SQL} - now()))) AS integer)) "
        "FROM public.generation_attempts "
        f"WHERE user_id = $1 AND created_at > now() - {RATE_LIMIT_WINDOW_SQL}"
    )
    try:
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1))", user_id
                )
                count = await conn.fetchval(count_sql, user_id)
                if count is not None and int(count) >= RATE_LIMIT_MAX_ATTEMPTS:
                    retry_after = await conn.fetchval(retry_sql, user_id)
                    raise HTTPException(
                        status_code=429,
                        detail=_error_detail(
                            "RATE_LIMITED",
                            "You've reached your generation limit. Please try again later.",
                            retry_after_seconds=int(retry_after or 1),
                        ),
                    )
                await conn.execute(
                    "INSERT INTO public.generation_attempts (user_id) VALUES ($1)",
                    user_id,
                )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to record generation attempt for user %s", user_id)
        raise HTTPException(
            status_code=500,
            detail=_error_detail(
                "INTERNAL_ERROR", "Something went wrong. Please try again."
            ),
        ) from exc


# Global transcript cache: shared across users, keyed by video_id, 7-day TTL.
# Only successful non-empty Monid transcripts are stored; failures, empty
# results, and timeouts are never cached. Cache DB errors degrade to a miss.
CACHE_LOCK_WAIT_SECONDS = 90.0
CACHE_POLL_INTERVAL_SECONDS = 0.5


def _cache_log(event: str, video_id: str, correlation_id=None, duration_ms=None) -> None:
    """Structured cache event log line. Never include transcript content,
    API keys, or other sensitive data — only the video ID, correlation ID,
    and timings."""
    suffix = f" duration_ms={duration_ms:.1f}" if duration_ms is not None else ""
    logger.info(
        "%s video_id=%s correlation_id=%s%s",
        event,
        video_id,
        correlation_id or "-",
        suffix,
    )


async def _cache_get_transcript(
    video_id: str, correlation_id=None, *, quiet: bool = False
) -> List[str] | None:
    """Return cached transcript lines for a video, or None on miss/expiry.

    Logs exactly one of CACHE_HIT / CACHE_MISS / CACHE_EXPIRED per lookup
    (unless quiet, used for the locked double-check to avoid duplicates).
    """
    started = time.perf_counter()
    try:
        row = await _get_pool().fetchrow(
            """
            SELECT transcript, segments, expires_at > NOW() AS is_current
            FROM public.transcript_cache
            WHERE video_id = $1
            """,
            video_id,
        )
    except Exception:
        logger.exception("Transcript cache lookup failed for video %s", video_id)
        return None
    duration_ms = (time.perf_counter() - started) * 1000
    if row is None:
        if not quiet:
            _cache_log("CACHE_MISS", video_id, correlation_id, duration_ms)
        return None
    if not row["is_current"]:
        if not quiet:
            _cache_log("CACHE_EXPIRED", video_id, correlation_id, duration_ms)
        return None
    if not str(row["transcript"] or "").strip():
        if not quiet:
            _cache_log("CACHE_MISS", video_id, correlation_id, duration_ms)
        return None
    segments = row["segments"]
    if isinstance(segments, list) and segments:
        texts = [
            str(seg.get("text") or "")
            for seg in segments
            if isinstance(seg, dict)
        ]
        lines = transcript_service.clean_lines(texts)
        if lines:
            if not quiet:
                _cache_log("CACHE_HIT", video_id, correlation_id, duration_ms)
            return lines
    lines = transcript_service.clean_lines(str(row["transcript"] or "").splitlines())
    if not lines:
        if not quiet:
            _cache_log("CACHE_MISS", video_id, correlation_id, duration_ms)
        return None
    if not quiet:
        _cache_log("CACHE_HIT", video_id, correlation_id, duration_ms)
    return lines


async def _cache_put_transcript(video_id: str, result, correlation_id=None) -> None:
    """Store a successful transcript (refreshing any expired row)."""
    text = (result.text or "").strip()
    if not text:
        return
    segments_payload = [
        {
            "startMs": segment.start_ms,
            "durationMs": segment.duration_ms,
            "text": segment.text,
        }
        for segment in result.segments
    ] or None
    started = time.perf_counter()
    try:
        await _get_pool().execute(
            """
            INSERT INTO public.transcript_cache
                (video_id, transcript, segments, language, expires_at)
            VALUES ($1, $2, $3, $4, NOW() + interval '7 days')
            ON CONFLICT (video_id) DO UPDATE SET
                transcript = EXCLUDED.transcript,
                segments = EXCLUDED.segments,
                language = EXCLUDED.language,
                created_at = NOW(),
                expires_at = EXCLUDED.expires_at
            """,
            video_id,
            text,
            segments_payload,
            result.language or None,
        )
    except Exception:
        logger.exception("Failed to cache transcript for video %s", video_id)
        return
    _cache_log(
        "CACHE_STORE", video_id, correlation_id,
        (time.perf_counter() - started) * 1000,
    )


async def _fetch_and_cache_transcript(
    video_id: str, languages: List[str], correlation_id=None
) -> List[str]:
    """Fetch via Monid under a per-video advisory lock, then cache.

    Session-level pg_try_advisory_lock on one pooled connection (no open
    transaction while Monid runs) ensures concurrent misses for the same
    video make one Monid call: contenders poll the cache until the holder
    saves the transcript. Lock/DB failures fall back to a direct fetch.
    Monid errors propagate (TranscriptTimeout/TranscriptUnavailable) and
    are never cached.
    """
    lock_key = f"transcript:{video_id}"
    wait_started = time.perf_counter()
    wait_logged = False
    while True:
        try:
            async with _get_pool().acquire() as conn:
                locked = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext($1))", lock_key
                )
                if locked:
                    try:
                        # Quiet double-check: the caller already logged HIT/MISS.
                        cached = await _cache_get_transcript(
                            video_id, correlation_id, quiet=True
                        )
                        if cached is not None:
                            return cached
                        fetch_started = time.perf_counter()
                        result = await transcript_service.fetch_transcript(
                            video_id, languages
                        )
                        _cache_log(
                            "MONID_FETCH", video_id, correlation_id,
                            (time.perf_counter() - fetch_started) * 1000,
                        )
                        await _cache_put_transcript(video_id, result, correlation_id)
                        return result.lines
                    finally:
                        await conn.execute(
                            "SELECT pg_advisory_unlock(hashtext($1))", lock_key
                        )
        except (TranscriptTimeout, TranscriptUnavailable):
            raise
        except Exception as exc:
            logger.warning(
                "Transcript cache lock unavailable for video %s; fetching directly: %r",
                video_id,
                exc,
            )
            fetch_started = time.perf_counter()
            result = await transcript_service.fetch_transcript(video_id, languages)
            _cache_log(
                "MONID_FETCH", video_id, correlation_id,
                (time.perf_counter() - fetch_started) * 1000,
            )
            await _cache_put_transcript(video_id, result, correlation_id)
            return result.lines

        # Another request is fetching this video: log contention once per
        # waiting request (not per poll), then poll until it lands.
        if not wait_logged:
            _cache_log(
                "CACHE_WAIT", video_id, correlation_id,
                (time.perf_counter() - wait_started) * 1000,
            )
            wait_logged = True
        if time.perf_counter() - wait_started > CACHE_LOCK_WAIT_SECONDS:
            raise TranscriptTimeout(
                "Timed out waiting for transcript cache for video " + video_id
            )
        await asyncio.sleep(CACHE_POLL_INTERVAL_SECONDS)
        cached = await _cache_get_transcript(video_id, correlation_id)
        if cached is not None:
            return cached


# 5. API Routes
@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post(
    "/api/v1/flashcards/generate",
    response_model=ConversationDetail,
    status_code=201,
)
async def generate_flashcards_endpoint(
    payload: GenerateRequest,
    user_id: str = Depends(get_current_user),
):
    url_str = str(payload.youtube_url)

    # Per-stage timings for the [PERFORMANCE] log on success (see below).
    # Correlation ID ties this request's cache/Monid log lines together.
    correlation_id = uuid4().hex[:12]
    perf_started = time.perf_counter()
    stage_times = {
        "URL validation": 0.0,
        "Rate limit check": 0.0,
        "Transcript cache": 0.0,
        "Monid transcript": 0.0,
        "Transcript processing": 0.0,
        "AI generation": 0.0,
        "Response serialization": 0.0,
    }

    stage_started = time.perf_counter()
    try:
        video_id = transcript_service.extract_video_id(url_str)
    except ValueError as exc:
        logger.warning("Invalid YouTube URL submitted: %r", url_str)
        raise HTTPException(
            status_code=400,
            detail=_error_detail(
                "INVALID_URL", "Please enter a valid YouTube video URL."
            ),
        ) from exc
    stage_times["URL validation"] = time.perf_counter() - stage_started

    # Per-user rate limit (5 accepted attempts / rolling 30 min), recorded
    # before cache lookup, Monid, and AI work so accepted attempts count
    # even if later stages fail — cache hits consume one attempt too. The
    # global transcript cache (7-day TTL) is checked after this; an explicit
    # pasted_transcript value bypasses both cache and Monid.
    stage_started = time.perf_counter()
    await _check_and_record_attempt(user_id)
    stage_times["Rate limit check"] = time.perf_counter() - stage_started

    transcript_chunks: List[str] | None = None

    # Only an explicit pasted_transcript submission carries that field. Strip it and
    # ignore the field entirely when it is empty or holds a URL instead of
    # transcript text (e.g. the video URL was sent by mistake), so a plain
    # URL submission falls through to Monid instead of failing with
    # TRANSCRIPT_TOO_SHORT.
    pasted = (payload.pasted_transcript or "").strip()
    if pasted.lower().startswith(("http://", "https://")):
        pasted = ""

    if pasted:
        stage_started = time.perf_counter()
        cleaned = transcript_service.clean_pasted(pasted)
        stage_times["Transcript processing"] = time.perf_counter() - stage_started
        if len(" ".join(cleaned).split()) < 50:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "TRANSCRIPT_TOO_SHORT",
                    "message": "That transcript looks too short. Paste the full transcript text (at least 50 words).",
                },
            )
        transcript_chunks = cleaned

    if transcript_chunks is None:
        try:
            # Global cache first; on miss, Monid under a per-video advisory
            # lock (see _fetch_and_cache_transcript). AI generation below
            # always runs fresh on every accepted request.
            stage_started = time.perf_counter()
            cached_lines = await _cache_get_transcript(video_id, correlation_id)
            stage_times["Transcript cache"] = time.perf_counter() - stage_started
            if cached_lines is not None:
                stage_started = time.perf_counter()
                transcript_chunks = cached_lines
                stage_times["Transcript processing"] = (
                    time.perf_counter() - stage_started
                )
            else:
                stage_started = time.perf_counter()
                transcript_chunks = await _fetch_and_cache_transcript(
                    video_id, payload.languages, correlation_id
                )
                stage_times["Monid transcript"] = time.perf_counter() - stage_started
        except TranscriptTimeout as exc:
            logger.warning("Monid transcript timeout for video %s: %r", video_id, exc)
            raise HTTPException(
                status_code=503,
                detail=_error_detail(
                    "TRANSCRIPT_TIMEOUT",
                    "Couldn't retrieve the transcript. Please try again.",
                ),
            ) from exc
        except TranscriptUnavailable as exc:
            logger.warning("Transcript unavailable for video %s: %r", video_id, exc)
            raise HTTPException(
                status_code=422,
                detail=_error_detail(
                    "TRANSCRIPT_UNAVAILABLE",
                    "Couldn't retrieve this video's transcript. Try another video.",
                ),
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected Monid transcript failure for video %s", video_id)
            raise HTTPException(
                status_code=500,
                detail=_error_detail(
                    "INTERNAL_ERROR", "Something went wrong. Please try again."
                ),
            ) from exc

    stage_started = time.perf_counter()
    try:
        deck = await ai_service.generate_flashcards(
            transcript_chunks, card_range=payload.card_range
        )
        stage_times["AI generation"] = time.perf_counter() - stage_started
    except ValueError as exc:
        logger.warning("AI generation rejected input for video %s: %r", video_id, exc)
        raise HTTPException(
            status_code=503,
            detail=_error_detail(
                "AI_GENERATION_FAILED",
                "Couldn't generate your content right now. Please try again.",
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to generate flashcards for video %s", video_id)
        raise HTTPException(
            status_code=503,
            detail=_error_detail(
                "AI_GENERATION_FAILED",
                "Couldn't generate your content right now. Please try again.",
            ),
        ) from exc

    title = _build_title(deck["video_summary"], url_str)

    try:
        row = await _get_pool().fetchrow(
            """
            INSERT INTO public.conversations
                (user_id, title, youtube_url, video_id, card_range, video_summary, flashcards)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING id, title, youtube_url, video_id, card_range,
                      video_summary, flashcards, created_at
            """,
            user_id,
            title,
            url_str,
            video_id,
            payload.card_range,
            deck["video_summary"],
            deck["flashcards"],
        )
    except asyncpg.exceptions.ForeignKeyViolationError as exc:
        logger.warning("Conversation insert FK violation for user %s", user_id)
        raise HTTPException(
            status_code=401,
            detail=_error_detail("UNAUTHENTICATED", "Please sign in again."),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to save conversation for user %s", user_id)
        raise HTTPException(
            status_code=500,
            detail=_error_detail(
                "INTERNAL_ERROR", "Something went wrong. Please try again."
            ),
        ) from exc

    stage_started = time.perf_counter()
    detail = ConversationDetail(**dict(row))
    stage_times["Response serialization"] = time.perf_counter() - stage_started

    logger.info(
        "[PERFORMANCE]\n%s\nTotal: %.3fs",
        "\n".join(
            f"{stage}: {elapsed:.3f}s" for stage, elapsed in stage_times.items()
        ),
        time.perf_counter() - perf_started,
    )
    return detail


@app.post("/api/v1/flashcards/followup", response_model=FollowUpResponse)
async def flashcard_followup(
    payload: FollowUpRequest,
    _user_id: str = Depends(get_current_user),
):
    try:
        result = await ai_service.explain_flashcard(
            question=payload.question,
            answer=payload.answer,
            topic_tag=payload.topic_tag,
            video_summary=payload.video_summary,
            user_prompt=payload.user_prompt,
        )
    except ValueError as exc:
        logger.warning("Follow-up rejected input for user %s: %r", _user_id, exc)
        raise HTTPException(
            status_code=503,
            detail=_error_detail(
                "AI_GENERATION_FAILED",
                "Couldn't generate your content right now. Please try again.",
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Failed to generate follow-up for user %s", _user_id)
        raise HTTPException(
            status_code=503,
            detail=_error_detail(
                "AI_GENERATION_FAILED",
                "Couldn't generate your content right now. Please try again.",
            ),
        ) from exc

    if isinstance(result, dict):
        return {
            "headline": result.get("headline", ""),
            "points": result.get("points", []),
            "tip": result.get("tip", ""),
        }
    return {
        "headline": result.headline,
        "points": result.points,
        "tip": result.tip,
    }


@app.get("/api/v1/conversations", response_model=List[ConversationSummary])
async def list_conversations(user_id: str = Depends(get_current_user)):
    rows = await _get_pool().fetch(
        """
        SELECT id, title, card_range, created_at
        FROM public.conversations
        WHERE user_id = $1
        ORDER BY created_at DESC
        """,
        user_id,
    )
    return [ConversationSummary(**dict(row)) for row in rows]


@app.get(
    "/api/v1/conversations/{conversation_id}",
    response_model=ConversationDetail,
)
async def get_conversation(
    conversation_id: UUID,
    user_id: str = Depends(get_current_user),
):
    row = await _get_pool().fetchrow(
        """
        SELECT id, title, youtube_url, video_id, card_range,
               video_summary, flashcards, created_at
        FROM public.conversations
        WHERE id = $1 AND user_id = $2
        """,
        conversation_id,
        user_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return ConversationDetail(**dict(row))


@app.delete("/api/v1/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID,
    user_id: str = Depends(get_current_user),
):
    result = await _get_pool().execute(
        "DELETE FROM public.conversations WHERE id = $1 AND user_id = $2",
        conversation_id,
        user_id,
    )
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return Response(status_code=204)
