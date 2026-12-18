"""Lightweight AI service: Gemini primary, Groq fallback, via AsyncOpenAI.

Configure in backend/.env:
    GEMINI_API_KEY=...   (primary; model defaults to gemini-2.5-flash,
                          base https://generativelanguage.googleapis.com/v1beta/openai)
    GROQ_API_KEY=...     (fallback; model defaults to llama-3.3-70b-versatile,
                          base https://api.groq.com/openai/v1)
Optional overrides: GEMINI_BASE_URL, GEMINI_MODEL, GROQ_BASE_URL, GROQ_MODEL.
Uses response_format=json_object + json.loads (no strict schema parsing),
so free models without structured-output support still work.
"""

import asyncio
import json
import os
from typing import List, Literal

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

load_dotenv()

GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
GROQ_DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_DEFAULT_MODEL = "llama-3.3-70b-versatile"
FALLBACK_CHAR_LIMIT = 24000
# Fallback (Groq free tier) rejects prompts over its tokens-per-minute
# budget (observed: HTTP 413, limit 8000 TPM, a 24000-char prompt requested
# 11176 tokens). Retry fallbacks with progressively smaller token budgets
# instead of one fixed char limit; chars are estimated at 3 per token and
# the smaller retry absorbs estimator error (dense text runs ~2 chars/token).
FALLBACK_TOKEN_BUDGETS = (6000, 3000)
CHARS_PER_TOKEN_ESTIMATE = 3
# Backoff between primary retries on transient failures (e.g. Gemini 503
# "high demand", which is usually temporary).
RETRY_BACKOFF_SECONDS = (1.0, 2.0)


class Flashcard(BaseModel):
    question: str = Field(description="A clear, specific question testing a core concept from the video.")
    answer: str = Field(description="A concise, accurate answer based directly on the transcript.")
    difficulty: Literal["easy", "medium", "hard"] = Field(description="Difficulty level of the concept.")
    topic_tag: str = Field(description="A 1-2 word category tag (e.g., 'Validation', 'Routing').")


class FlashcardDeck(BaseModel):
    video_summary: str = Field(description="A 1-2 sentence overview of what the video covers.")
    flashcards: List[Flashcard] = Field(description="The requested number of high-value flashcards covering the key takeaways.")


class FollowUpResponse(BaseModel):
    headline: str = Field(description="A short, punchy 1-sentence core takeaway.")
    points: List[str] = Field(description="2 to 4 concise, plain-text bullet points without leading asterisks or markdown.")
    tip: str = Field(default="", description="Optional short memory hook, example summary, or quick check question.")


CARD_RANGE_COUNTS = {
    "1-5": 5,
    "1-10": 10,
}


class FlashcardAIService:
    def __init__(self):
        self._providers = []

        gemini_key = os.getenv("GEMINI_API_KEY")
        if gemini_key:
            gemini_base = os.getenv("GEMINI_BASE_URL") or GEMINI_DEFAULT_BASE_URL
            gemini_model = os.getenv("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL
            self._providers.append(
                ("Gemini", AsyncOpenAI(base_url=gemini_base, api_key=gemini_key), gemini_model)
            )

        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            groq_base = os.getenv("GROQ_BASE_URL") or GROQ_DEFAULT_BASE_URL
            groq_model = os.getenv("GROQ_MODEL") or GROQ_DEFAULT_MODEL
            self._providers.append(
                ("Groq", AsyncOpenAI(base_url=groq_base, api_key=groq_key), groq_model)
            )

        if not self._providers:
            raise ValueError(
                "No AI API key configured in backend/.env "
                "(set GEMINI_API_KEY and/or GROQ_API_KEY)."
            )

        # Backwards-compatible attributes for the primary provider.
        _, self.client, self.model_name = self._providers[0]
        self.base_url = self.client.base_url

    @staticmethod
    def _truncate_messages(messages, limit=FALLBACK_CHAR_LIMIT):
        truncated = [dict(m) for m in messages]
        if not truncated:
            return truncated
        idx = max(
            range(len(truncated)),
            key=lambda i: len(str(truncated[i].get("content", ""))),
        )
        content = str(truncated[idx].get("content", ""))
        if len(content) > limit:
            truncated[idx]["content"] = content[:limit]
        return truncated

    @staticmethod
    def _error_status(exc: Exception) -> int | None:
        """HTTP status from an SDK exception attribute, else best-effort parse."""
        code = getattr(exc, "status_code", None)
        if isinstance(code, int):
            return code
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return code
        text = str(exc)
        for candidate in (413, 429, 500, 502, 503, 504):
            if str(candidate) in text:
                return candidate
        return None

    @classmethod
    def _is_transient(cls, exc: Exception) -> bool:
        if cls._error_status(exc) in (429, 500, 502, 503, 504):
            return True
        text = str(exc).lower()
        return "timed out" in text or "timeout" in text or "high demand" in text

    @classmethod
    def _is_too_large(cls, exc: Exception) -> bool:
        if cls._error_status(exc) in (413, 429):
            return True
        text = str(exc).lower()
        return (
            "413" in text
            or "tokens per minute" in text
            or "rate_limit_exceeded" in text
            or "request too large" in text
        )

    async def _ask_json(self, messages, temperature):
        """Try Gemini first; on failure fall back to Groq (truncated input).

        Primary: full prompt, with bounded backoff retries on transient
        errors (e.g. Gemini 503 high demand). Fallback: progressively
        smaller token budgets, retrying smaller when the provider rejects
        the request as too large (e.g. Groq HTTP 413 TPM limit), so a long
        transcript still produces a deck instead of failing outright.
        """
        errors = []
        for idx, (name, client, model) in enumerate(self._providers):
            if idx == 0:
                budgets: list[int | None] = [None]
            else:
                budgets = [
                    tokens * CHARS_PER_TOKEN_ESTIMATE
                    for tokens in FALLBACK_TOKEN_BUDGETS
                ]
            for budget_idx, char_limit in enumerate(budgets):
                use_messages = (
                    messages
                    if char_limit is None
                    else self._truncate_messages(messages, char_limit)
                )
                transient_retries = 0
                while True:
                    try:
                        completion = await client.chat.completions.create(
                            model=model,
                            messages=use_messages,
                            response_format={"type": "json_object"},
                            temperature=temperature,
                        )
                        content = completion.choices[0].message.content
                        if not content:
                            raise RuntimeError(f"{name} returned an empty response")
                        return json.loads(content)
                    except Exception as exc:
                        errors.append(f"{name}: {exc!r}")
                        is_last_budget = budget_idx == len(budgets) - 1
                        if not is_last_budget and self._is_too_large(exc):
                            break  # retry this provider with a smaller budget
                        if (
                            idx == 0
                            and transient_retries < len(RETRY_BACKOFF_SECONDS)
                            and self._is_transient(exc)
                        ):
                            await asyncio.sleep(
                                RETRY_BACKOFF_SECONDS[transient_retries]
                            )
                            transient_retries += 1
                            continue
                        break
            if idx + 1 < len(self._providers):
                next_name = self._providers[idx + 1][0]
                print(
                    f"[ai] {name} failed ({errors[-1] if errors else 'unknown'}); "
                    f"falling back to {next_name}...",
                    flush=True,
                )
        raise RuntimeError("All AI providers failed: " + " | ".join(errors))

    @staticmethod
    def _card_count(card_range: str) -> int:
        return CARD_RANGE_COUNTS.get(card_range, CARD_RANGE_COUNTS["1-10"])

    async def generate_flashcards(
        self, transcript_chunks: List[str], card_range: str = "1-10"
    ) -> dict:
        full_transcript = "\n".join(transcript_chunks).strip()
        if not full_transcript:
            raise ValueError("Transcript cannot be empty.")

        card_count = self._card_count(card_range)
        system_instruction = (
            "You are an expert educator and flashcard creator. "
            f"Analyze the provided YouTube video transcript and extract exactly {card_count} high-yield flashcards. "
            "Focus on key concepts, definitions, and practical takeaways—ignore sponsor reads, intros, and outros. "
            "Keep questions clear and answers concise so they fit well on interactive study cards. "
            "Respond with ONLY valid JSON with exactly these keys: "
            '{"video_summary": string, "flashcards": [{"question": string, '
            '"answer": string, "difficulty": "easy" | "medium" | "hard", "topic_tag": string}]}. '
            "No markdown, no extra keys, no code fences."
        )
        messages = [
            {"role": "system", "content": system_instruction},
            {
                "role": "user",
                "content": f"Generate {card_count} study flashcards from this transcript:\n\n{full_transcript}",
            },
        ]

        data = await self._ask_json(messages, temperature=0.3)
        deck = FlashcardDeck(**data)
        result = deck.model_dump()
        result["flashcards"] = result["flashcards"][:card_count]
        return result

    async def explain_flashcard(
        self,
        question: str,
        answer: str,
        topic_tag: str,
        video_summary: str,
        user_prompt: str,
    ) -> FollowUpResponse:
        """Answer a follow-up about one flashcard as structured plain text."""
        prompt = (
            f"Video context:\n{video_summary or 'Not available'}\n\n"
            f"Flashcard topic: {topic_tag or 'General'}\n"
            f"Flashcard question: {question}\n"
            f"Flashcard answer: {answer}\n\n"
            f"Student's follow-up: {user_prompt}\n\n"
            "Respond directly to the student's follow-up question."
        )
        system_instruction = (
            "You are a friendly, encouraging study tutor. Help the student "
            "understand this specific flashcard clearly and concisely. "
            "Respond with ONLY valid JSON with exactly these keys: "
            '{"headline": string, "points": [string, string], "tip": string}. '
            "headline is one short punchy sentence; points are 2 to 4 concise "
            "plain-text bullet points; tip is an optional short memory hook, "
            "example summary, or quick check question (empty string if none). "
            "Use simple language and relatable examples. Do NOT include raw "
            "markdown symbols such as *, **, or # anywhere inside the strings, "
            "and do not prefix points with asterisks or dashes. "
            "No markdown, no extra keys, no code fences."
        )
        messages = [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt},
        ]

        data = await self._ask_json(messages, temperature=0.5)
        structured = FollowUpResponse(**data)

        def clean(value: str) -> str:
            cleaned = (value or "").strip()
            while cleaned.startswith(("*", "-")):
                cleaned = cleaned[1:].lstrip()
            return cleaned.replace("**", "").strip()

        headline = clean(structured.headline)
        points = [p for p in (clean(p) for p in structured.points) if p]
        tip = clean(structured.tip)
        if not headline and points:
            headline = points.pop(0)
        if not headline:
            raise RuntimeError("AI model failed to return a structured explanation.")
        return FollowUpResponse(headline=headline, points=points, tip=tip)


# Backwards-compatible alias (older imports).
GeminiFlashcardService = FlashcardAIService
