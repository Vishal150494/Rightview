import { QueryClient } from '@tanstack/react-query'
import { afterEach, expect, test, vi } from 'vitest'
import { api } from './client'

afterEach(() => { vi.unstubAllGlobals() })

test.each([
  ['{"detail":"Unavailable"}', 'Unavailable'],
  ['{"detail":[]}', 'Request failed'],
  ['<html>unexpected</html>', 'Request failed'],
])('handles error response %s', async (body, detail) => {
  vi.stubGlobal('fetch', async () => new Response(body, { status: 503 }))
  await expect(api(new QueryClient(), '/api/me')).rejects.toMatchObject({ status: 503, detail })
})
