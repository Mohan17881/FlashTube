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
  constructor(message, code, status) {
    super(message)
    this.name = 'ApiError'
    this.code = code || null
    this.status = status
  }
}

// `detail` may be a plain string, a structured { code, message } object,
// or a FastAPI validation array. Normalize all of them to { message, code }.
function normalizeErrorDetail(detail, fallback) {
  if (typeof detail === 'string' && detail.trim()) {
    return { message: detail, code: null }
  }
  if (Array.isArray(detail) && detail.length) {
    const message = detail.map((item) => item?.msg).filter(Boolean).join(' ')
    if (message) return { message, code: null }
  }
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) {
      return {
        message: detail.message,
        code: typeof detail.code === 'string' ? detail.code : null,
      }
    }
    if (typeof detail.detail === 'string' && detail.detail.trim()) {
      return { message: detail.detail, code: null }
    }
  }
  return { message: fallback, code: null }
}

async function parseJson(response, fallback) {
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const { message, code } = normalizeErrorDetail(data?.detail, fallback)
    throw new ApiError(message, code, response.status)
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

export async function generateFlashcardDeck(youtubeUrl, cardRange, options = {}, pastedTranscript = null) {
  // Only a paste-panel submission passes pastedTranscript. The first
  // request for a plain URL must send only youtube_url and card_range:
  // trim the paste and never send empty or URL-shaped values as a
  // transcript (the backend applies the same ignore rule).
  const pasted = typeof pastedTranscript === 'string' ? pastedTranscript.trim() : ''
  const includePasted = Boolean(pasted) && !/^https?:\/\//i.test(pasted)
  const response = await authFetch('/api/v1/flashcards/generate', {
    ...options,
    ...jsonPost({
      youtube_url: youtubeUrl,
      card_range: cardRange,
      ...(includePasted ? { pasted_transcript: pasted } : {}),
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
