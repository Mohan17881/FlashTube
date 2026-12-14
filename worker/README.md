# FlashTube transcript worker

A tiny FastAPI service that runs on a **home (non-cloud) IP** and fetches
YouTube captions with `youtube-transcript-api`. YouTube blocks cloud
provider IPs (such as Railway), so the production backend cannot fetch
captions directly. Instead it calls this worker over HTTP, caches the
result in Neon (`public.transcript_cache`), and only asks the user to
paste a transcript when the worker is unreachable or blocked.

**This machine must stay online** (and awake) for automatic caption
fetching to work. When it is offline, users still succeed by pasting the
transcript manually, and pasted/worker transcripts are cached for the
next request.

## Run it

From this `worker/` directory on the home machine:

```bash
pip install -r requirements.txt
# PowerShell:  $env:WORKER_SECRET = "choose-a-long-random-secret"
# bash:        export WORKER_SECRET="choose-a-long-random-secret"
uvicorn worker:app --port 8001
```

`WORKER_SECRET` is required: without it the worker rejects every request
with `401`. Set the **same** value as `WORKER_SECRET` on the backend
(Railway).

Quick check (new terminal):

```bash
curl http://127.0.0.1:8001/health
curl -H "x-secret: $WORKER_SECRET" "http://127.0.0.1:8001/transcript/dQw4w9WgXcQ?lang=en&lang=en-US"
```

## Expose it to Railway with a tunnel

The backend runs in the cloud, so it needs a public HTTPS URL for the
worker. Pick one tunnel and point `WORKER_URL` (Railway) at it, with no
trailing path:

Cloudflare Tunnel (named tunnel recommended):

```bash
cloudflared tunnel create flashtube-transcript
cloudflared tunnel route dns flashtube-transcript transcript.example.com
cloudflared tunnel --url http://127.0.0.1:8001
# or, with a named tunnel config: cloudflared tunnel run flashtube-transcript
```

ngrok (quick alternative):

```bash
ngrok http 8001
```

Then set on Railway:

```
WORKER_URL=https://transcript.example.com
WORKER_SECRET=<same secret as on the worker>
```

Treat the tunnel URL and secret as credentials: anyone who knows both
can use your home IP to fetch captions. Use a long random secret, and
prefer a named Cloudflare Tunnel (stable hostname) over a random ngrok
URL, which changes on every restart.

## API

`GET /transcript/{video_id}?lang=en&lang=en-US` with header
`x-secret: <WORKER_SECRET>`

- `200` -> `{"lines": ["...", ...]}`
- `401` -> missing/wrong secret
- `404` -> subtitles disabled, no transcript in the requested language,
  or video unavailable/private (friendly message in `detail`)
- `502` -> fetch failed or YouTube blocked this IP too (`detail` says blocked)

`GET /health` -> `{"status": "ok"}` (no secret required)
