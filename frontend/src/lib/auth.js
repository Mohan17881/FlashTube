import { createAuthClient } from '@neon/neon-js/auth'
import { BetterAuthVanillaAdapter } from '@neon/neon-js/auth/vanilla/adapters'

const authUrl = import.meta.env.DEV
  ? `${window.location.origin}/neondb/auth`
  : import.meta.env.VITE_NEON_AUTH_URL

function resolveAuthUrl(value) {
  if (!value) {
    throw new Error(
      'Missing VITE_NEON_AUTH_URL. Add your Neon Auth base URL to frontend/.env.local and restart the Vite dev server.',
    )
  }
  try {
    const parsed = new URL(value)
    const isLocalHttp =
      parsed.protocol === 'http:' &&
      ['localhost', '127.0.0.1'].includes(parsed.hostname)
    if (parsed.protocol !== 'https:' && !isLocalHttp) throw new Error()
    return parsed.toString().replace(/\/$/, '')
  } catch {
    throw new Error(
      'Invalid VITE_NEON_AUTH_URL. It must be an absolute HTTPS URL such as https://<endpoint>/neondb/auth.',
    )
  }
}

let neonAuthUrl
try {
  neonAuthUrl = resolveAuthUrl(authUrl)
} catch (error) {
  console.error(`[Neon Auth] ${error.message}`)
  throw error
}

// Session token (from the `set-auth-token` header): sent as Bearer to Neon
// Auth itself so sign-in survives browsers blocking third-party cookies.
// This is NOT the EdDSA JWT sent to FastAPI; see lib/token.js.
export const BEARER_TOKEN_KEY = 'neon_auth_bearer_token'
let cachedJwt = null

export function getStoredBearerToken() {
  try {
    return localStorage.getItem(BEARER_TOKEN_KEY) || undefined
  } catch {
    return undefined
  }
}

export function storeBearerToken(token) {
  if (!token) return
  try {
    localStorage.setItem(BEARER_TOKEN_KEY, token)
  } catch {
    // Storage unavailable (private mode); cookies still apply there.
  }
}

export function clearBearerToken() {
  cachedJwt = null
  try {
    localStorage.removeItem(BEARER_TOKEN_KEY)
  } catch {
    // Ignore unavailable storage.
  }
}

export function getCachedJwt() {
  return cachedJwt
}

export function setCachedJwt(value) {
  cachedJwt = value
}

function captureTokenFromUrl() {
  try {
    if (typeof window === 'undefined') return
    const url = new URL(window.location.href)
    const token =
      url.searchParams.get('token') || url.searchParams.get('access_token')
    if (!token) return
    storeBearerToken(token)
    url.searchParams.delete('token')
    url.searchParams.delete('access_token')
    window.history.replaceState({}, '', url.toString())
  } catch {
    // Ignore malformed URLs; normal cookie sign-in still applies.
  }
}

// Capture ?token=... before creating the client so the first /get-session
// request already sends the persisted Bearer session token. The OAuth
// `neon_auth_session_verifier` param is left for the Neon adapter.
captureTokenFromUrl()

export const authClient = createAuthClient(neonAuthUrl, {
  adapter: BetterAuthVanillaAdapter({
    fetchOptions: {
      credentials: 'include',
      auth: {
        type: 'Bearer',
        token: () => getStoredBearerToken(),
      },
      onSuccess: (ctx) => {
        try {
          const authToken =
            ctx.response?.headers?.get?.('set-auth-token') ||
            ctx.response?.headers?.get?.('set-auth-jwt')
          if (authToken) storeBearerToken(authToken)
        } catch {
          // Ignore malformed success contexts.
        }
      },
    },
  }),
})

export async function signInWithGoogle() {
  await authClient.signIn.social({
    provider: 'google',
    callbackURL: window.location.origin,
  })
}

export async function signOut() {
  try {
    await authClient.signOut()
  } finally {
    clearBearerToken()
  }
}

export {
  getAuthHeaders,
  getJwtToken,
  SessionExpiredError,
  SESSION_EXPIRED_MESSAGE,
} from './token.js'
