import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Literal
from urllib.parse import urlparse
from uuid import UUID

import asyncpg
import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, HttpUrl
from jwt import PyJWKClient

from services.ai_service import FlashcardAIService
from services.transcript_service import TranscriptBlocked, YouTubeTranscriptService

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
    try:
        yield
    finally:
        await db_pool.close()
        db_pool = None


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


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


DAILY_GENERATION_LIMIT = _int_env("DAILY_GENERATION_LIMIT", 20)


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
        raise HTTPException(status_code=503, detail="Database connection is not ready.")
    return db_pool


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    unauthorized = HTTPException(
        status_code=401,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    if jwks_client is None:
        raise HTTPException(status_code=500, detail="Neon Auth JWKS is not configured.")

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


async def _cache_get(video_id: str) -> List[str] | None:
    """Return cached transcript lines for a video, or None on a cache miss.

    The pool has a jsonb codec registered, so `lines` comes back as a
    Python list. Cache failures (e.g. migration 002 not yet applied) are
    logged and treated as a miss so generation can still fall through to
    the worker / pasted transcript.
    """
    try:
        row = await _get_pool().fetchrow(
            "SELECT lines FROM public.transcript_cache WHERE video_id = $1",
            video_id,
        )
    except Exception:
        logger.exception("Transcript cache lookup failed for video %s", video_id)
        return None
    if row is None:
        return None
    lines = row["lines"]
    if not lines:
        return None
    return list(lines)


async def _cache_put(video_id: str, lines: List[str], source: str) -> None:
    """Cache transcript lines, ignoring duplicates. Pass the Python list
    directly: the pool's jsonb codec encodes it (do not json.dumps)."""
    if not lines:
        return
    try:
        await _get_pool().execute(
            """
            INSERT INTO public.transcript_cache (video_id, lines, source)
            VALUES ($1, $2, $3)
            ON CONFLICT (video_id) DO NOTHING
            """,
            video_id,
            lines,
            source,
        )
    except Exception:
        logger.exception("Failed to cache transcript for video %s", video_id)


async def _check_daily_limit(user_id: str) -> None:
    """Raise 429 when the user already generated DAILY_GENERATION_LIMIT
    decks in the last 24 hours."""
    try:
        recent_count = await _get_pool().fetchval(
            """
            SELECT count(*) FROM public.conversations
            WHERE user_id = $1 AND created_at >= now() - interval '24 hours'
            """,
            user_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to check daily generation limit for user %s", user_id)
        raise HTTPException(
            status_code=500,
            detail="Could not verify your generation limit. Please try again.",
        ) from exc
    if recent_count is not None and int(recent_count) >= DAILY_GENERATION_LIMIT:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "RATE_LIMITED",
                "message": "Daily generation limit reached. Please try again tomorrow.",
            },
        )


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

    try:
        video_id = transcript_service.extract_video_id(url_str)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await _check_daily_limit(user_id)

    # Fallback chain: Neon cache -> pasted transcript -> home worker.
    transcript_chunks = await _cache_get(video_id)

    # Only a paste-panel submission carries pasted_transcript. Strip it and
    # ignore the field entirely when it is empty or holds a URL instead of
    # transcript text (e.g. the video URL was sent by mistake), so a plain
    # URL submission falls through to the worker instead of failing with
    # TRANSCRIPT_TOO_SHORT.
    pasted = (payload.pasted_transcript or "").strip()
    if pasted.lower().startswith(("http://", "https://")):
        pasted = ""

    if transcript_chunks is None and pasted:
        cleaned = transcript_service.clean_pasted(pasted)
        if len(" ".join(cleaned).split()) < 50:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "TRANSCRIPT_TOO_SHORT",
                    "message": "That transcript looks too short. Paste the full transcript text (at least 50 words).",
                },
            )
        transcript_chunks = cleaned
        await _cache_put(video_id, cleaned, "pasted")

    if transcript_chunks is None:
        try:
            transcript_chunks = await transcript_service.fetch_from_worker(
                video_id, payload.languages
            )
        except TranscriptBlocked as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "TRANSCRIPT_BLOCKED",
                    "message": "Couldn't fetch captions automatically. Paste the transcript instead.",
                },
            ) from exc
        except RuntimeError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "TRANSCRIPT_UNAVAILABLE",
                    "message": str(exc),
                },
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected transcript worker failure for video %s", video_id)
            raise HTTPException(
                status_code=500,
                detail="Failed to fetch the transcript. Please try again.",
            ) from exc
        await _cache_put(video_id, transcript_chunks, "worker")

    try:
        deck = await ai_service.generate_flashcards(
            transcript_chunks, card_range=payload.card_range
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to generate flashcards for video %s", video_id)
        raise HTTPException(
            status_code=500, detail="Failed to generate flashcards. Please try again."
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
        raise HTTPException(
            status_code=401,
            detail="Authenticated user is not available in Neon Auth.",
        ) from exc
    except Exception as exc:
        logger.exception("Failed to save conversation for user %s", user_id)
        raise HTTPException(
            status_code=500, detail="Failed to save conversation. Please try again."
        ) from exc

    return ConversationDetail(**dict(row))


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
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to generate follow-up for user %s", _user_id)
        raise HTTPException(
            status_code=500, detail="Failed to generate follow-up. Please try again."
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
