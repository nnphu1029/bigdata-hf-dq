import { getRuntimeConfig } from '../app/runtime-config'
import { ApiError } from './errors'

interface RequestOptions extends RequestInit {
  timeoutMs?: number
}

export async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const {
    timeoutMs = 30_000,
    signal,
    ...init
  } = options

  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')

  if (typeof init.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const requestSignal = signal
    ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)])
    : AbortSignal.timeout(timeoutMs)

  let response: Response

  try {
    response = await fetch(path, {
      ...init,
      headers,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: requestSignal,
    })
  } catch (error) {
    if (signal?.aborted) throw error

    throw new ApiError(
      0,
      requestSignal.aborted ? 'TIMEOUT' : 'NETWORK_ERROR',
      requestSignal.aborted
        ? 'Request timed out'
        : 'Unable to connect to backend',
    )
  }

  if (!response.ok) {
    const details: unknown = await response.json().catch(() => null)

    throw new ApiError(
      response.status,
      `HTTP_${response.status}`,
      `Request failed (${response.status})`,
      details,
    )
  }

  if (response.status === 204) return undefined as T

  return await response.json() as T
}

export const api = {
  get<T>(path: string, signal?: AbortSignal) {
    return request<T>(
      `${getRuntimeConfig().apiBaseUrl}${path}`,
      { signal },
    )
  },

  post<T>(path: string, body: unknown, idempotencyKey?: string) {
    return request<T>(
      `${getRuntimeConfig().apiBaseUrl}${path}`,
      {
        method: 'POST',
        body: JSON.stringify(body),
        headers: idempotencyKey
          ? { 'Idempotency-Key': idempotencyKey }
          : undefined,
      },
    )
  },

  upload<T>(path: string, body: FormData, signal?: AbortSignal) {
    return request<T>(
      `${getRuntimeConfig().apiBaseUrl}${path}`,
      {
        method: 'POST',
        body,
        signal,
        timeoutMs: 300_000,
      },
    )
  },
}
