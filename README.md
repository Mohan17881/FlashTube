FlashTube

Turn any YouTube video into interactive study flashcards in seconds.
Try FlashTube Live · https://flashtube-u.netlify.app/

Overview

FlashTube is an AI-powered study companion that extracts transcripts from YouTube videos, generates structured Q&A flashcard decks, and pairs every card with an interactive AI tutor. Designed with a calm, distraction-free Notion-inspired interface, FlashTube helps students turn lectures, tutorials, and talks into active recall sessions effortlessly.

Key Features

• YouTube-to-Flashcards in Seconds: Paste any standard (youtube.com/watch?v=...), short (youtu.be/...), or Shorts URL and choose between 1–5 or 1–10 high-yield flashcards.
• Resilient Dual-LLM Generation: Powered by Google Gemini (gemini-2.5-flash) as the primary model with automatic failover to Groq (openai/gpt-oss-20b / llama-3.3-70b-versatile) for uninterrupted reliability.
• Interactive 3D Flip Cards: Tactile Notion-style cards featuring topic tags, color-coded difficulty badges (Easy, Medium, Hard), and full keyboard navigation (Space to flip, ← / → arrows to navigate).
• Per-Card AI Follow-Up Tutor: Ask follow-up questions on any card using one-tap study prompts (Explain simply, Real-world example, Memory trick, Quick quiz me) or custom queries—formatted into clean, scannable study notes.
• Seamless Google Sign-In & Cloud History: Start exploring right away; sign in with Google via Neon Auth when generating a deck to automatically save and sync your study history across devices in Neon Serverless Postgres.
• Mobile-First Responsive Workspace: Engineered to fit cleanly from 320px mobile screens to desktop monitors with a slide-over history drawer.

System Architecture

Show Code
Download diagram SVG

Tech Stack


Layer	Technologies
Frontend
	React 19, Vite, Tailwind CSS, Notion Design System
Backend
	Python 3.13, FastAPI, Uvicorn, Pydantic
AI & Transcripts
	OpenAI SDK (AsyncOpenAI), Google Gemini, Groq, Monid YouTube Transcript API
Database & Auth
	Neon Serverless PostgreSQL (asyncpg + JSONB), Neon Auth (Google OAuth)
Hosting
	Netlify (Frontend), Railway (Backend API)

Transcript Fallback Flow

The backend fetches transcripts from Monid's free YouTube Transcript API (`POST https://api.monid.ai/v1/run`, provider `sft`, endpoint `/free/youtube/transcript`, `maxCost: 0`), which works from cloud IPs where YouTube blocks direct caption fetches. Generating a deck proceeds in this order:

1. **Validate + rate limit**: the YouTube URL is validated, then an atomic per-user check records the attempt (5 accepted attempts per rolling 30 minutes per authenticated user; the sixth gets `429` with `retry_after_seconds`). This happens before any cache lookup, and cache hits still consume an attempt. See `backend/migrations/003_generation_attempts.sql` (also created idempotently at backend startup).
2. **Pasted transcript (API only)**: if a client explicitly supplies `pasted_transcript`, it is cleaned (timestamps and bracketed text removed) and required to have at least 50 words. The UI never sends this field, and pasted values bypass the cache.
3. **Global transcript cache**: `public.transcript_cache` (keyed by `video_id`, 7-day TTL; see `backend/migrations/004_transcript_cache.sql`, applied in production and also created idempotently at startup) is shared across users. A hit reuses the stored transcript/segments without calling Monid; a miss fetches from Monid under a per-video advisory lock (concurrent misses make one Monid call; no DB transaction is held open during the Monid request) and saves only successful non-empty transcripts. Expired rows refresh on next use; failures are never cached.
4. **Monid API**: the backend `POST`s the canonical `https://www.youtube.com/watch?v={video_id}` URL as `input.body.video` with `Authorization: Bearer {MONID_API_KEY}`, validates `status == "COMPLETED"`, and reads `output.text` plus the timestamped `output.segments` and `output.language`.
5. **Automatic only — no manual paste step**: failures return structured friendly errors (`422 TRANSCRIPT_UNAVAILABLE`, `503 TRANSCRIPT_TIMEOUT`, `503 AI_GENERATION_FAILED`) with no provider details; the UI shows the mapped message in a calm banner under the URL input. AI generation always runs fresh per accepted request — only transcripts are cached, never generated decks.

The standalone home worker in `worker/` (which uses `youtube-transcript-api` on a non-cloud IP) is retained for reference but is no longer called by the backend.

Railway Environment Variables

Set these on the Railway backend service (see `backend/.env.example` for the full annotated list):

- `DATABASE_URL`, `NEON_AUTH_BASE_URL`, `NEON_AUTH_JWKS_URL`: Neon database and auth.
- `GEMINI_API_KEY` and/or `GROQ_API_KEY`: AI providers.
- `ALLOWED_ORIGINS`: the exact production frontend origin, e.g. `https://flashtube-u.netlify.app`.
- `ENV=production`: restricts CORS to the exact `ALLOWED_ORIGINS` list (non-production also allows any `*.netlify.app` origin for previews).
- `MONID_API_KEY`: Monid API key used as a bearer token for the free transcript endpoint (sent with `maxCost: 0`, so no paid execution is used). Without it, generation returns `422 TRANSCRIPT_UNAVAILABLE`.
- Generation rate limit is fixed in code for V1: 5 accepted attempts per authenticated user per rolling 30 minutes (`429` + `retry_after_seconds` beyond that).

The backend calls Monid over HTTPS with `httpx` (already in `backend/requirements.txt`); it does not install `youtube-transcript-api`, which lives only in `worker/requirements.txt` on the home machine.

