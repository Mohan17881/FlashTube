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

