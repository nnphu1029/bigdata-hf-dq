import { afterEach, describe, expect, it, vi } from 'vitest'
import { request } from '../../src/api/client'
import { isRetryableError } from '../../src/api/errors'

afterEach(() => vi.unstubAllGlobals())

describe('HTTP client', () => {
  it('returns JSON response', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: 'healthy' })),
    ))

    await expect(request('/health')).resolves.toEqual({
      status: 'healthy',
    })
  })

  it('handles HTTP errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response('{}', { status: 403 }),
    ))

    await expect(request('/health')).rejects.toMatchObject({
      status: 403,
      code: 'HTTP_403',
    })
  })

  it('handles network failures', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(
      new TypeError('Network failure'),
    ))

    const error = await request('/health').catch(e => e)

    expect(error.code).toBe('NETWORK_ERROR')
    expect(isRetryableError(error)).toBe(true)
  })
})
