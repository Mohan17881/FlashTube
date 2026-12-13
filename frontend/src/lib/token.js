import {
  authClient,
  getCachedJwt,
  setCachedJwt,
  storeBearerToken,
} from './auth.js'

export const SESSION_EXPIRED_MESSAGE =
  'Your session expired. Please sign in again.'

export class SessionExpiredError extends Error {
  constructor(message = SESSION_EXPIRED_MESSAGE) {
    super(message)
    this.name = 'SessionExpiredError'
    this.code = 'SESSION_EXPIRED'
  }
}

function decodeJwtPayload(token) {
  if (typeof token !== 'string') return null
  const parts = token.split('.')
  if (parts.length !== 3) return null
  try {
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4)
    return JSON.parse(atob(padded))
  } catch {
    return null
  }
}

function jwtExpiryMs(token) {
  const payload = decodeJwtPayload(token)
  return typeof payload?.exp === 'number' ? payload.exp * 1000 : null
}

function isFreshJwt(token, skewMs = 30000) {
  const exp = jwtExpiryMs(token)
  return exp !== null && exp > Date.now() + skewMs
}

async function tokenFromSession({ forceFetch = false } = {}) {
  try {
    const result = forceFetch
      ? await authClient.getSession({
          fetchOptions: { headers: { 'X-Force-Fetch': 'true' } },
        })
      : await authClient.getSession()
    if (result?.error) return null
    return result?.data?.session?.token ?? null
  } catch {
    return null
  }
}

async function tokenFromTokenEndpoint() {
  try {
    if (typeof authClient.token !== 'function') return null
    // X-Force-Fetch bypasses the Neon adapter session cache, which would
    // otherwise answer /token with cached session data instead of a JWT.
    // The stored session token rides along via fetchOptions.auth.
    const result = await authClient.token({
      fetchOptions: { headers: { 'X-Force-Fetch': 'true' } },
    })
    const raw =
      result?.data?.token ??
      (typeof result?.data === 'string' ? result.data : result?.token)
    if (typeof raw !== 'string') return null
    return jwtExpiryMs(raw) !== null ? raw : null
  } catch {
    return null
  }
}

function rememberJwt(token) {
  const expiresAtMs = jwtExpiryMs(token)
  if (token && expiresAtMs !== null) setCachedJwt({ token, expiresAtMs })
  return token
}

function freshCachedJwt(skewMs = 15000) {
  const cached = getCachedJwt()
  if (!cached) return null
  if (cached.expiresAtMs > Date.now() + skewMs) return cached.token
  setCachedJwt(null)
  return null
}

async function resolveBearerToken({ forceRefresh = false } = {}) {
  if (forceRefresh) {
    setCachedJwt(null)
  } else {
    const cached = freshCachedJwt()
    if (cached) return cached
  }
  // Preferred path: mint a fresh EdDSA JWT via Neon Auth's /token endpoint.
  const minted = await tokenFromTokenEndpoint()
  if (minted && jwtExpiryMs(minted) > Date.now()) return rememberJwt(minted)
  // Ensure a session token is captured, then check if it is itself a JWT.
  const sessionToken = await tokenFromSession({ forceFetch: true })
  if (sessionToken) {
    storeBearerToken(sessionToken)
    if (isFreshJwt(sessionToken)) return rememberJwt(sessionToken)
  }
  const mintedRetry = await tokenFromTokenEndpoint()
  if (mintedRetry && jwtExpiryMs(mintedRetry) > Date.now()) {
    return rememberJwt(mintedRetry)
  }
  // Never send the opaque session token to FastAPI: it is not the EdDSA
  // JWT the backend verifies and would only produce a raw 401.
  throw new SessionExpiredError()
}

export async function getJwtToken(options = {}) {
  return resolveBearerToken({ forceRefresh: Boolean(options?.forceRefresh) })
}

let inFlightHeaders = null

export async function getAuthHeaders(options = {}) {
  const forceRefresh = Boolean(options?.forceRefresh)
  if (!forceRefresh && inFlightHeaders) return inFlightHeaders
  const promise = resolveBearerToken({ forceRefresh }).then((token) => ({
    Authorization: `Bearer ${token}`,
  }))
  if (!forceRefresh) {
    inFlightHeaders = promise
    promise.then(
      () => {
        if (inFlightHeaders === promise) inFlightHeaders = null
      },
      () => {
        if (inFlightHeaders === promise) inFlightHeaders = null
      },
    )
  }
  return promise
}
