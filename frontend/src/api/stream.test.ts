import { QueryClient } from '@tanstack/react-query'
import { afterEach, expect, test, vi } from 'vitest'
import { sessionKey } from './client'
import { askStream } from './stream'

afterEach(() => { vi.unstubAllGlobals() })

function setup(response: Response) {
  const cache = new QueryClient()
  cache.setQueryData(sessionKey, { username: 'demo', roles: [], csrf_token: crypto.randomUUID() })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response))
  const handlers = { onQueued: vi.fn(), onStarted: vi.fn(), onDelta: vi.fn(), onFinal: vi.fn(), onError: vi.fn() }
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

test('decodes queue positions and start, ignoring invalid positions', async () => {
  const queued = (data: unknown) => 'event: queued\ndata: ' + JSON.stringify(data) + '\n\n'
  const frames = [null, {}, { ahead: '2' }, { ahead: true }, { ahead: 0 }, { ahead: -1 }, { ahead: 1.5 }]
  const { handlers, run } = setup(new Response(
    frames.map(queued).join('') + queued({ ahead: 3 }) + queued({ ahead: 1 }) +
    'event: started\ndata: {}\n\nevent: final\ndata: {"answer":"Done","refused":false,"sources":[]}\n\n'))
  await run()
  expect(handlers.onQueued.mock.calls).toEqual([[3], [1]])
  expect(handlers.onStarted.mock.calls).toEqual([[]])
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
  expect(handlers.onError.mock.calls).toEqual([['Lost connection to Rightview. Try again in a minute.']])
})

test('reports a dropped connection while reading the stream', async () => {
  const { handlers, run } = setup(new Response(new ReadableStream({
    start(stream) { stream.error(new TypeError('read failed')) },
  })))
  await run()
  expect(handlers.onError.mock.calls).toEqual([['Lost connection to Rightview. Try again in a minute.']])
})

test('reports a failed fetch before the stream opens', async () => {
  const { handlers, run } = setup(new Response(''))
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')))
  await run()
  expect(handlers.onError.mock.calls).toEqual([['Lost connection to Rightview. Try again in a minute.']])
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
