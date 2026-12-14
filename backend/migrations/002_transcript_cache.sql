-- Run manually in the Neon SQL editor. Do not auto-run against production.
CREATE TABLE IF NOT EXISTS public.transcript_cache (
  video_id TEXT PRIMARY KEY,
  lines JSONB NOT NULL,
  source TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);
