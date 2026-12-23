import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const source = { folder: 'Policies', name: 'Leave.pdf', page: 2, file_id: 1 }
const asks = (request: ReturnType<typeof vi.fn>) => request.mock.calls.filter(call => call[0] === '/api/ask/stream')
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement

async function start(failure?: Response) {
  let stream!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(c) { stream = c } })
  const identity = { username: 'demo', roles: [], csrf_token: crypto.randomUUID() }
  // Answer by URL: the header also asks /api/upload/folders, and its timing is not part of these tests.
  const request = vi.fn((url: string) => Promise.resolve(
    url === '/api/me' ? Response.json(identity)
      : url === '/api/health' ? Response.json({ status: 'ok' })
        : url === '/api/upload/folders' ? Response.json([])
          : url === '/api/me/access-map' ? Response.json({ admin: false, lit: [] })
            : failure ?? new Response(body)))
  vi.stubGlobal('fetch', request)
  history.replaceState(null, '', '/')
  const view = render(<App />)
  await screen.findByText('Server status: ok')
  const input = screen.getByRole('textbox')
  const type = (value: string) => fireEvent.change(input, { target: { value } })
  const emit = (name: string, data: unknown) => stream.enqueue(
    new TextEncoder().encode('event: ' + name + '\ndata: ' + JSON.stringify(data) + '\n\n'))
  type('Leave?')
  return { input, type, emit, request, identity, view }
}

test('Enter sends only the question with CSRF and final replaces the draft as plain text', async () => {
  const { input, type, emit, request, identity } = await start()
  type('x'.repeat(501))
  expect(button('Send').disabled).toBe(true)
  type('Leave?')
  fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
  expect(asks(request)).toHaveLength(0)
  fireEvent.keyDown(input, { key: 'Enter' })
  const [path, options] = asks(request)[0]
  expect(path).toBe('/api/ask/stream')
  expect(options.method).toBe('POST')
  expect(JSON.parse(options.body)).toEqual({ question: 'Leave?' })
  expect(options.headers.get('X-CSRF-Token') === identity.csrf_token).toBe(true)
  emit('delta', { text: 'First ' })
  emit('delta', { text: 'draft' })
  await screen.findByText('First draft')
  expect(screen.getByText('Checking access…')).toBeDefined()
  type('Next')
  expect(button('Send').disabled).toBe(true)
  const answer = '<script>bad()</script> <b>x</b>'
  emit('final', { answer, refused: false, sources: [source] })
  expect((await screen.findByText(answer)).children.length).toBe(0)
  expect(screen.queryByText('First draft')).toBeNull()
  const citation = screen.getByText('Policies / Leave.pdf, page 2')
  expect(citation.className).toContain('inline-flex')
  expect(citation.className).toContain('font-mono')
  expect(screen.getByRole('textbox').closest('[data-slot=card-content]')?.className).toContain('px-3')
  expect(document.activeElement).toBe(input)
})

test('refusal replaces provisional text and hides sources', async () => {
  const { emit } = await start()
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  await screen.findByText('Draft')
  emit('final', { answer: 'Refused', refused: true, sources: [source] })
  await screen.findByText('Refused')
  expect(screen.queryByText('Draft')).toBeNull()
  expect(screen.getByText('Nothing from files outside your access was read.')).toBeTruthy()
  expect(screen.queryByText(/Leave.pdf/)).toBeNull()
})

test('stream errors discard drafts and allow another question', async () => {
  const { emit, type } = await start()
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  emit('error', { detail: 'Unavailable' })
  expect((await screen.findByRole('alert')).textContent).toContain('Unavailable')
  expect(screen.queryByText('Draft')).toBeNull()
  type('Again')
  expect(button('Send').disabled).toBe(false)
})

test('shows the shutdown message and clears a provisional answer', async () => {
  const { emit } = await start()
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  await screen.findByText('Draft')
  const detail = "Rightview was stopped. Try again when it's back."
  emit('error', { detail })
  expect((await screen.findByRole('alert')).textContent).toContain(detail)
  expect(screen.queryByText('Draft')).toBeNull()
})

test.each(['Audit log unavailable', 'Rightview is busy. Try again in a minute.'])('shows the 503 detail %s', async detail => {
  await start(Response.json({ detail }, { status: 503 }))
  fireEvent.click(button('Send'))
  expect((await screen.findByRole('alert')).textContent).toContain(detail)
})

test('shows sending, queue position, document reading and access checks in order', async () => {
  const { emit } = await start()
  fireEvent.click(button('Send'))
  expect(screen.getByText('Sending…')).toBeDefined()
  emit('queued', { ahead: 3 })
  await screen.findByText('Waiting for 3 earlier questions…')
  emit('queued', { ahead: 1 })
  await screen.findByText('Waiting for 1 earlier question…')
  emit('started', {})
  await screen.findByText('Reading your documents…')
  emit('delta', { text: 'Draft' })
  await screen.findByText('Checking access…')
})

test('Stop while waiting aborts the request and marks the answer stopped', async () => {
  const { emit, request } = await start()
  fireEvent.click(button('Send'))
  emit('queued', { ahead: 1 })
  await screen.findByText('Waiting for 1 earlier question…')
  fireEvent.click(button('Stop'))
  expect(asks(request)[0][1].signal.aborted).toBe(true)
  expect(screen.getByText('Stopped (not a final answer)')).toBeDefined()
})

test.each(['Stop', 'New chat', 'unmount'])('%s aborts the active request', async action => {
  const { emit, request, view } = await start()
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  await screen.findByText('Draft')
  if (action === 'unmount') view.unmount()
  else fireEvent.click(button(action))
  expect(asks(request)[0][1].signal.aborted).toBe(true)
  if (action === 'Stop') {
    expect(screen.getByText('Stopped (not a final answer)')).toBeDefined()
    expect(screen.getByText('Draft')).toBeDefined()
  } else {
    expect(screen.queryByText('Leave?')).toBeNull()
    expect(screen.queryByText('Draft')).toBeNull()
  }
})


test('suggestions fill and focus the composer without sending', async () => {
  const { input, request } = await start()
  for (const question of ['How many earned leave days do I get per year?', 'What was my net pay in November?', 'What is the daily meal limit when travelling?']) {
    fireEvent.click(button(question))
    expect((input as HTMLTextAreaElement).value).toBe(question)
    expect(document.activeElement).toBe(input)
    expect(asks(request)).toHaveLength(0)
  }
})

test('count warns at 450 characters', async () => {
  const { type } = await start()
  type('x'.repeat(450))
  expect(screen.getByText('450 / 500 · 50 left').className).toContain('text-warning-foreground')
})


test('following the conversation keeps new answers in view', async () => {
  const scroll = vi.fn()
  const original = HTMLElement.prototype.scrollIntoView
  HTMLElement.prototype.scrollIntoView = scroll
  try {
    const { emit } = await start()
    fireEvent.click(button('Send'))
    emit('delta', { text: 'Following' })
    await screen.findByText('Following')
    expect(scroll).toHaveBeenCalled()
  } finally {
    HTMLElement.prototype.scrollIntoView = original
  }
})
