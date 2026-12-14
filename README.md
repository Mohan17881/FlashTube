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
	OpenAI SDK (AsyncOpenAI), Google Gemini, Groq, youtube-transcript-api
Database & Auth
	Neon Serverless PostgreSQL (asyncpg + JSONB), Neon Auth (Google OAuth)
Hosting
	Netlify (Frontend), Railway (Backend API)

Transcript Fallback Flow

YouTube blocks captions fetched from cloud IPs, so the Railway backend never calls `youtube-transcript-api` directly. Generating a deck resolves the transcript in this order:

1. **Neon cache** (`public.transcript_cache`, keyed by `video_id`): a hit returns instantly with no network call. Setup: run `backend/migrations/002_transcript_cache.sql` once in the Neon SQL editor (it is not auto-run).
2. **Pasted transcript**: if the user pasted one, it is cleaned (timestamps and bracketed text removed), required to have at least 5 lines, then cached with `source = "pasted"`.
3. **Home transcript worker**: the backend `GET`s `{WORKER_URL}/transcript/{video_id}` with the `x-secret: WORKER_SECRET` header. The worker (`worker/worker.py`) runs on a non-cloud home IP, fetches captions, and the backend caches the result with `source = "worker"`.
4. **Paste panel**: if the worker is unset, unreachable, or blocked, the API returns a structured `422 TRANSCRIPT_BLOCKED` (or `TRANSCRIPT_UNAVAILABLE` when subtitles are disabled, missing, or the video is private) and the UI shows paste instructions under the URL input. Submitting calls the same generate endpoint with `pasted_transcript`.

Every successful transcript (worker or pasted) is cached, so repeat generations for the same video are instant. The home machine must stay online for step 3; steps 1, 2, and 4 keep working while it is off. See `worker/README.md` for running and tunnelling the worker.

Railway Environment Variables

Set these on the Railway backend service (see `backend/.env.example` for the full annotated list):

- `DATABASE_URL`, `NEON_AUTH_BASE_URL`, `NEON_AUTH_JWKS_URL`: Neon database and auth.
- `GEMINI_API_KEY` and/or `GROQ_API_KEY`: AI providers.
- `ALLOWED_ORIGINS`: the exact production frontend origin, e.g. `https://flashtube-u.netlify.app`.
- `ENV=production`: restricts CORS to the exact `ALLOWED_ORIGINS` list (non-production also allows any `*.netlify.app` origin for previews).
- `WORKER_URL`: public tunnel URL of the home worker, no trailing path.
- `WORKER_SECRET`: must match the secret configured on the worker.
- `DAILY_GENERATION_LIMIT`: max decks per user per 24 hours (default `20`; over-limit requests return `429`).

The backend no longer installs `youtube-transcript-api`; that dependency lives only in `worker/requirements.txt` on the home machine.

