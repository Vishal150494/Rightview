import { QueryClient } from '@tanstack/react-query'
import { afterEach, expect, test, vi } from 'vitest'
import { sessionKey } from './client'
import { askStream } from './stream'

afterEach(() => { vi.unstubAllGlobals() })

function setup(response: Response) {
  const cache = new QueryClient()
  cache.setQueryData(sessionKey, { username: 'demo', roles: [], csrf_token: crypto.randomUUID() })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response))
  const handlers = { onDelta: vi.fn(), onFinal: vi.fn(), onError: vi.fn() }
  const controller = new AbortController()
  return { handlers, controller, cache, run: () => askStream(cache, 'Question', controller.signal, handlers) }
}

test('decodes byte splits, skips invalid deltas and unknown events, and stops at final', async () => {
  const final = { answer: 'Done', refused: false, sources: [] }
  const bytes = new TextEncoder().encode(
    'event: other\ndata: {}\n\nevent: delta\ndata: bad\n\n' +
    'event: delta\r\ndata: {"text":"₹"}\r\n\r\n' +
    'event: final\ndata: ' + JSON.stringify(final) + '\n\nevent: error\ndata: bad\n\n')
  const { handlers, run } = setup(new Response(new ReadableStream({
    start(stream) {
      for (const byte of bytes) stream.enqueue(Uint8Array.of(byte))
      stream.close()
    },
  })))
  await run()
  expect(handlers.onDelta.mock.calls).toEqual([['₹']])
  expect(handlers.onFinal.mock.calls).toEqual([[final]])
  expect(handlers.onError).not.toHaveBeenCalled()
})

test.each(['final\ndata: bad', 'error\ndata: {}', 'final\ndata: {"answer":"partial"}', 'error'])(
  'rejects malformed terminal frame %s', async frame => {
    const { handlers, run } = setup(new Response('event: ' + frame + '\n\n'))
    await run()
    expect(handlers.onError.mock.calls).toEqual([['Something went wrong']])
    expect(handlers.onFinal).not.toHaveBeenCalled()
  })

test('reports an incomplete stream', async () => {
  const { handlers, run } = setup(new Response('event: final\ndata: {'))
  await run()
  expect(handlers.onError.mock.calls).toEqual([['The answer stopped early']])
})

test('abort during a pending read is silent', async () => {
  const { handlers, controller, run } = setup(new Response(new ReadableStream()))
  const done = run()
  await Promise.resolve()
  controller.abort()
  await done
  for (const handler of Object.values(handlers)) expect(handler).not.toHaveBeenCalled()
})

test('a rejected session clears the cache and throws before parsing', async () => {
  const { cache, run } = setup(Response.json({}, { status: 401 }))
  await expect(run()).rejects.toMatchObject({ status: 401 })
  expect(cache.getQueryData(sessionKey)).toBeNull()
})
