import { afterEach, expect, test, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from './App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const source = { folder: 'Policies', name: 'Leave.pdf', page: 2, file_id: 1 }
const asks = (request: ReturnType<typeof vi.fn>) => request.mock.calls.filter(call => call[0] === '/api/ask/stream')
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement

async function start(failure?: Response, loadHistory = () => Response.json({ username: 'demo', entries: [], has_more: false })) {
  let stream!: ReadableStreamDefaultController<Uint8Array>
  let finish!: () => void
  const finished = new Promise<void>(resolve => { finish = resolve })
  const body = new ReadableStream<Uint8Array>({ start(c) { stream = c }, cancel() { finish() } })
  const identity = { username: 'demo', roles: [], csrf_token: crypto.randomUUID() }
  // Answer by URL: the header also asks /api/upload/folders, and its timing is not part of these tests.
  const request = vi.fn((url: string) => Promise.resolve(
    url === '/api/me' ? Response.json(identity)
      : url === '/api/health' ? Response.json({ status: 'ok' })
        : url === '/api/upload/folders' ? Response.json([{ folder: 'Policies', readers: [], everyone: false }])
          : url === '/api/me/access-map' ? Response.json({ admin: false, lit: [] })
          : url === '/api/history' ? loadHistory()
            : url === '/api/files' ? Response.json([])
              : failure ?? new Response(body, { headers: { 'X-History-Id': '2' } })))
  vi.stubGlobal('fetch', request)
  history.replaceState(null, '', '/')
  const view = render(<App />)
  await screen.findByText('Server status: ok')
  const input = screen.getByRole('textbox')
  const type = (value: string) => fireEvent.change(input, { target: { value } })
  const emit = (name: string, data: unknown) => stream.enqueue(
    new TextEncoder().encode('event: ' + name + '\ndata: ' + JSON.stringify(data) + '\n\n'))
  type('Leave?')
  return { input, type, emit, request, identity, view, finished }
}

test('a stream survives Uploads and returning to Chat, then sign-out aborts it and clears the chat', async () => {
  let stream!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(c) { stream = c } })
  let username = 'meera'
  let signal: AbortSignal | undefined
  const question = 'Private live question'
  const savedQuestion = 'Private saved question'
  vi.stubGlobal('fetch', vi.fn(async (url: string, options: RequestInit) => {
    if (url === '/api/me' || url === '/api/login') {
      return Response.json({ username, roles: [], csrf_token: crypto.randomUUID() })
    }
    if (url === '/api/upload/folders') return Response.json(username === 'meera' ? [{ folder: 'Policies' }] : [])
    if (url === '/api/health' || url === '/api/logout') return Response.json({ status: 'ok' })
    if (url === '/api/me/access-map') return Response.json({ admin: false, lit: [] })
    if (url === '/api/files') return Response.json([])
    if (url === '/api/history') return Response.json({ username, has_more: false, entries: username === 'meera'
      ? [{ id: 1, asked_at: '2026-12-25', question: savedQuestion, status: 'answered',
          answer: 'Private saved answer', refused: false, sources: [source] },
        ...(signal ? [{ id: 2, asked_at: '2026-12-25', question, status: 'running',
          answer: null, refused: false, sources: [] }] : [])] : [] })
    if (url === '/api/ask/stream') {
      signal = options.signal ?? undefined
      return new Response(body, { headers: { 'X-History-Id': '2' } })
    }
    throw new Error(`Unexpected request ${url}`)
  }))
  history.replaceState(null, '', '/')
  render(<App />)
  await screen.findByText(savedQuestion, {}, { timeout: 5000 })
  fireEvent.change(screen.getByRole('textbox'), { target: { value: question } })
  fireEvent.click(button('Send'))
  const emit = (text: string) => stream.enqueue(new TextEncoder().encode(
    'event: delta\ndata: ' + JSON.stringify({ text }) + '\n\n'))
  emit('Private live answer')
  await screen.findByText('Private live answer')
  fireEvent.click(screen.getByRole('link', { name: 'Uploads' }))
  await waitFor(() => expect(location.pathname).toBe('/upload'))
  expect(signal?.aborted).toBe(false)
  emit(' still running')
  fireEvent.click(screen.getByRole('link', { name: 'Chat' }))
  await screen.findByText('Private live answer still running', {}, { timeout: 5000 })
  await screen.findByText(savedQuestion, {}, { timeout: 5000 })
  expect(screen.getAllByText(question)).toHaveLength(1)
  fireEvent.click(button('Log out'))
  await screen.findByLabelText('Username')
  expect(signal?.aborted).toBe(true)
  username = 'rohan'
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: username } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: crypto.randomUUID() } })
  fireEvent.click(button('Log in'))
  await screen.findByRole('heading', { name: 'Ask your documents' }, { timeout: 5000 })
  expect(screen.queryByText(/Private (saved|live)/)).toBeNull()
}, 15000)

test('an answer that finished on Uploads stays hidden until history returns it', async () => {
  const answer = 'Finished on Uploads'
  let entries: unknown[] = []
  let unavailable = false
  const { emit, finished } = await start(undefined, () => unavailable
    ? Response.json({}, { status: 503 }) : Response.json({ username: 'demo', entries, has_more: false }))
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  await screen.findByText('Draft')
  fireEvent.click(screen.getByRole('link', { name: 'Uploads' }))
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'Ask your documents' })).toBeNull())
  await act(async () => {
    emit('final', { answer, refused: false, sources: [source] })
    await finished
  })

  unavailable = true
  fireEvent.click(screen.getByRole('link', { name: 'Chat' }))
  expect(screen.queryByText(answer)).toBeNull()
  await screen.findByText('Could not load chat history.')
  expect(screen.queryByText(answer)).toBeNull()

  unavailable = false
  entries = [{ id: 2, question: 'Leave?', answer, status: 'answered', refused: false, sources: [source] }]
  fireEvent.click(button('Retry'))
  await screen.findByText(answer)
})

test('an earlier history response for another account clears the chat and refreshes the identity', async () => {
  let username = 'meera'
  let refresh!: (response: Response) => void
  const refreshed = new Promise<Response>(resolve => { refresh = resolve })
  const request = vi.fn(async (url: string) => {
    if (url === '/api/me') return username === 'meera'
      ? Response.json({ username, roles: [], csrf_token: crypto.randomUUID() }) : refreshed
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([])
    if (url === '/api/me/access-map') return Response.json({ admin: false, lit: [] })
    if (url.startsWith('/api/history')) return Response.json({ username, has_more: username === 'meera', entries: [{
      id: username === 'meera' ? 2 : 1, question: `${username}'s question`, answer: null, status: 'stopped',
      refused: false, sources: [],
    }] })
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  history.replaceState(null, '', '/')
  render(<App />)
  await screen.findByText("meera's question")
  expect(screen.getByText('meera')).toBeTruthy()
  username = 'rohan'
  await act(async () => fireEvent.click(button('Show earlier questions')))
  expect(screen.queryByText("rohan's question")).toBeNull()
  await waitFor(() => expect(screen.queryByText("meera's question")).toBeNull())
  refresh(Response.json({ username, roles: [], csrf_token: crypto.randomUUID() }))
  await screen.findByText('rohan')
  await screen.findByText("rohan's question")
})

test('the chat describes how saved history is shown', async () => {
  await start()
  expect(screen.getByText('Each question is answered on its own. Your questions and answers are saved until you delete them. They are shown only to your account. The restricted audit log also keeps questions.')).toBeTruthy()
})

test('history retries, pages older questions, and keeps entries when deletion fails', async () => {
  const confirm = vi.fn(() => true)
  vi.stubGlobal('confirm', confirm)
  const identity = { username: 'demo', roles: [], csrf_token: crypto.randomUUID() }
  const entry = (id: number, question: string, status: string) => ({
    id, question, status, asked_at: '2026-12-25', answer: null, refused: false, sources: [],
  })
  let unavailable = true
  let deleted = false
  let cleared = false
  let deleteStatus = 503
  const request = vi.fn(async (url: string, options: RequestInit) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([])
    if (url === '/api/me/access-map') return Response.json({ admin: false, lit: [] })
    if (url === '/api/history?before=2') {
      return Response.json({ username: identity.username, entries: [entry(1, 'Older question', 'stopped')], has_more: false })
    }
    if (options.method === 'DELETE') {
      expect(new Headers(options.headers).get('X-CSRF-Token') === identity.csrf_token).toBe(true)
      if (url === '/api/history/2') {
        if (deleteStatus === 503) return Response.json({ detail: 'History is unavailable' }, { status: 503 })
        deleted = true
        return Response.json({ detail: 'Question not found' }, { status: 404 })
      } else {
        expect(url).toBe('/api/history')
        cleared = true
      }
      return Response.json({ status: 'ok' })
    }
    if (url === '/api/history') {
      if (unavailable) return Response.json({}, { status: 503 })
      return Response.json({ username: identity.username, entries: deleted || cleared ? [] : [entry(2, 'Newest question', 'hidden')],
        has_more: !cleared })
    }
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  history.replaceState(null, '', '/')
  render(<App />)
  await screen.findByText('Could not load chat history.')
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'A new question' } })
  expect(button('Send').disabled).toBe(false)
  unavailable = false
  fireEvent.click(button('Retry'))
  await screen.findByText('This answer is hidden. You no longer have access to a file it used, or the file has changed or been removed.')
  fireEvent.click(button('New chat'))
  expect(screen.queryByText('Newest question')).toBeNull()
  expect(request.mock.calls.some(([, options]) => options.method === 'DELETE')).toBe(false)
  fireEvent.click(button('Show earlier questions'))
  await screen.findByText('Newest question')
  fireEvent.click(button('Show earlier questions'))
  await screen.findByText('Stopped before an answer.')
  expect(screen.getAllByRole('heading', { level: 2 }).map(item => item.textContent))
    .toEqual(['Older question', 'Newest question'])
  fireEvent.click(button('Delete question: Newest question'))
  await screen.findByText('History is unavailable')
  expect(screen.getByText('Newest question')).toBeTruthy()
  deleteStatus = 404
  fireEvent.click(button('Delete question: Newest question'))
  await waitFor(() => expect(screen.queryByText('Newest question')).toBeNull())
  expect(screen.queryByText('Question not found')).toBeNull()
  fireEvent.click(button('Clear history'))
  expect(confirm).toHaveBeenCalledWith("Delete all your questions and answers? This can't be undone. The audit log keeps the questions.")
  await waitFor(() => expect(screen.queryByText('Older question')).toBeNull())
})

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
  expect(screen.getByText('Stopped before an answer.')).toBeDefined()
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

test('returning to Chat shows only the saved stopped question', async () => {
  let entries: unknown[] = []
  const { emit } = await start(undefined, () => Response.json({ username: 'demo', entries, has_more: false }))
  fireEvent.click(button('Send'))
  emit('delta', { text: 'Draft' })
  await screen.findByText('Draft')
  fireEvent.click(button('Stop'))
  expect(screen.getByText('Draft')).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: 'Uploads' }))
  entries = [{ id: 2, question: 'Leave?', answer: null, status: 'stopped', refused: false, sources: [] }]
  fireEvent.click(screen.getByRole('link', { name: 'Chat' }))
  await screen.findByText('Stopped before an answer.')
  expect(screen.queryByText('Draft')).toBeNull()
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
  const root = { scrollTop: 0, scrollHeight: 1000 }
  Object.defineProperty(document, 'scrollingElement', { configurable: true, value: root })
  try {
    const { emit } = await start()
    fireEvent.click(button('Send'))
    emit('delta', { text: 'Following' })
    await screen.findByText('Following')
    expect(root.scrollTop).toBe(root.scrollHeight)
  } finally {
    Reflect.deleteProperty(document, 'scrollingElement')
  }
})
