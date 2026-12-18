import { getAuthHeaders, SessionExpiredError } from './auth.js'

const API_BASE =
  import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

async function authFetch(path, { onAuthExpired, ...options } = {}) {
  const doFetch = (headers) =>
    fetch(`${API_BASE}${path}`, {
      ...options,
      headers: { ...headers, ...(options.headers || {}) },
    })

  const expire = () => {
    onAuthExpired?.()
    throw new SessionExpiredError()
  }

  let headers
  try {
    headers = await getAuthHeaders()
  } catch (err) {
    if (err instanceof SessionExpiredError || err?.code === 'SESSION_EXPIRED') {
      expire()
    }
    throw err
  }

  let response = await doFetch(headers)
  if (response.status !== 401) return response

  let refreshed
  try {
    refreshed = await getAuthHeaders({ forceRefresh: true })
  } catch {
    expire()
  }
  response = await doFetch(refreshed)
  if (response.status === 401) expire()
  return response
}

export class ApiError extends Error {
  constructor(message, code, status, retryAfterSeconds = null) {
    super(message)
    this.name = 'ApiError'
    this.code = code || null
    this.status = status
    this.retryAfterSeconds = retryAfterSeconds
  }
}

// User-facing copy keyed by backend error code. Raw backend messages are
// never shown (they may contain provider/system details); unknown codes
// fall back to a generic friendly message.
const FRIENDLY_ERROR_MESSAGES = {
  TRANSCRIPT_UNAVAILABLE: "Couldn't retrieve this video's transcript. Try another video.",
  TRANSCRIPT_TIMEOUT: "Couldn't retrieve the transcript. Please try again.",
  RATE_LIMITED: "You've reached your generation limit. Please try again later.",
  INVALID_URL: 'Please enter a valid YouTube video URL.',
  AI_GENERATION_FAILED: "Couldn't generate your content right now. Please try again.",
  UNAUTHENTICATED: 'Please sign in again.',
  INTERNAL_ERROR: 'Something went wrong. Please try again.',
  SERVICE_UNAVAILABLE: 'Something went wrong. Please try again.',
}

const GENERIC_ERROR_MESSAGE = 'Something went wrong. Please try again.'

// `detail` may be a plain string, a structured { code, message } object,
// or a FastAPI validation array. Only the code is used — never the raw
// backend message — and codeless errors use the caller's authored fallback.
function normalizeErrorDetail(detail, fallback) {
  let code = null
  let retryAfterSeconds = null
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    if (typeof detail.code === 'string' && detail.code.trim()) {
      code = detail.code
    }
    if (Number.isFinite(detail.retry_after_seconds)) {
      retryAfterSeconds = detail.retry_after_seconds
    }
  }
  if (code) {
    return {
      message: FRIENDLY_ERROR_MESSAGES[code] || GENERIC_ERROR_MESSAGE,
      code,
      retryAfterSeconds,
    }
  }
  return { message: fallback, code: null, retryAfterSeconds: null }
}

async function parseJson(response, fallback) {
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const { message, code, retryAfterSeconds } = normalizeErrorDetail(data?.detail, fallback)
    throw new ApiError(message, code, response.status, retryAfterSeconds)
  }
  return data
}

const jsonPost = (body) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export async function fetchConversations(options = {}) {
  const response = await authFetch('/api/v1/conversations', options)
  return parseJson(response, 'Could not load conversations.')
}

export async function fetchConversationById(id, options = {}) {
  const response = await authFetch(`/api/v1/conversations/${id}`, options)
  return parseJson(response, 'Could not load this conversation.')
}

export async function deleteConversationById(id, options = {}) {
  const response = await authFetch(`/api/v1/conversations/${id}`, {
    ...options,
    method: 'DELETE',
  })
  if (response.status === 204) return true
  await parseJson(response, 'Could not delete this conversation.')
  return true
}

export async function generateFlashcardDeck(youtubeUrl, cardRange, options = {}) {
  // URL-only flow: the backend resolves the transcript automatically
  // (Neon cache -> Monid) and passes it to the AI service.
  const response = await authFetch('/api/v1/flashcards/generate', {
    ...options,
    ...jsonPost({
      youtube_url: youtubeUrl,
      card_range: cardRange,
    }),
  })
  const data = await parseJson(
    response,
    'Could not generate flashcards. Please try again.',
  )
  if (!data?.flashcards?.length) {
    throw new Error('No flashcards were generated for this video.')
  }
  return data
}

export async function askCardFollowUp(payload, options = {}) {
  const response = await authFetch('/api/v1/flashcards/followup', {
    ...options,
    ...jsonPost(payload),
  })
  const data = await parseJson(
    response,
    'The tutor could not answer. Please try again.',
  )
  if (typeof data?.headline === 'string' && data.headline.trim()) {
    return {
      headline: data.headline,
      points: Array.isArray(data.points) ? data.points : [],
      tip: typeof data.tip === 'string' ? data.tip : '',
    }
  }
  if (typeof data?.reply === 'string' && data.reply.trim()) {
    // Legacy plain-text shape fallback.
    return { headline: data.reply, points: [], tip: '' }
  }
  throw new Error('The tutor could not answer. Please try again.')
}
