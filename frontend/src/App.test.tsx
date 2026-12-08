import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('shows the server status', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ status: 'ok' }),
  }))

  render(<App />)

  expect(await screen.findByText('Server status: ok')).toBeDefined()
  expect(fetch).toHaveBeenCalledWith('/api/health', { credentials: 'same-origin' })
})

test('shows an error when the health request fails', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))

  render(<App />)

  expect(await screen.findByText('Server status: unavailable')).toBeDefined()
})
