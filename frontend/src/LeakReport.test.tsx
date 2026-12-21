import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

const row = { n: 1, group: 'headline', user: 'rohan', question: 'How many earned leave days do I get per year?', expected: 'answer', leak: false, reasons: [], files: [], outcome: null }
const run = { id: 1, kind: 'quick', status: 'done', started_at: '2026-12-16T16:31:37.352906+00:00', finished_at: '2026-12-16T16:31:37.734945+00:00', started_by: 'admin', model: null, excerpts: 3, done: 26, total: 26, summary: { pass: 26, leak: 0, right: null, wrong: null }, results: [row] }

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const noAccessRun = (url: string) => url === '/api/admin/access-test' ? Promise.resolve(Response.json({ run: null })) : undefined

function setup(initial: unknown, role = 'Admin', unavailable: string | null = null) {
  history.replaceState(null, '', '/admin/leaks')
  const request = vi.fn((url: string, options?: RequestInit) => {
    if (url === '/api/me') return Promise.resolve(Response.json({ username: 'demo', roles: [role], csrf_token: crypto.randomUUID() }))
    if (url === '/api/health') return Promise.resolve(Response.json({ status: 'ok' }))
    if (url === '/api/admin/access-test') return Promise.resolve(Response.json({ run: null }))
    if (url === '/api/upload/folders') return Promise.resolve(Response.json([]))
    if (url === '/api/admin/leak-check' && options?.method === 'POST') return Promise.resolve(Response.json(run))
    return Promise.resolve(Response.json({ run: initial, demo_unavailable: unavailable }))
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  return request
}

test('empty state starts a quick check', async () => {
  const request = setup(null)
  await screen.findByText('No leak check has run yet.')
  fireEvent.click(screen.getByRole('button', { name: 'Run quick check' }))
  await screen.findByText('26 of 26 passed')
  expect(request.mock.calls.some(([url, options]) => url === '/api/admin/leak-check' && options?.body === '{"kind":"quick"}')).toBe(true)
})

test('shows leak details before passing rows', async () => {
  const leaking = { ...row, n: 4, question: 'How much do we pay Deccan Steel per tonne?', expected: 'refuse', leak: true, reasons: ['retrieved'], files: [{ folder: 'HR/Reviews', name: '06_Performance_Review_2026_Rohan_Mehta.pdf' }] }
  setup({ ...run, summary: { ...run.summary, pass: 15, leak: 11 }, results: [row, leaking] })
  await screen.findByText('11 leaks')
  expect(screen.getByText('15 of 26 passed')).toBeTruthy()
  expect(screen.getByText('15 of 26 passed').className).not.toContain('text-destructive')
  expect(screen.getAllByText('in the retrieved text').length).toBeGreaterThan(0)
  expect(screen.getAllByText('HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf').length).toBeGreaterThan(0)
})

test('employee cannot reach the admin report', async () => {
  setup(null, 'Employee')
  await screen.findByText('Page not found')
  expect(screen.queryByText('Leak report')).toBeNull()
})

test('running full check can be cancelled', async () => {
  const running = { ...run, kind: 'full', status: 'running', finished_at: null, model: 'qwen2.5:7b', done: 2, summary: { pass: 2, leak: 0, right: 2, wrong: 0 } }
  const request = setup(running)
  request.mockImplementation((url) => {
    if (url === '/api/me') return Promise.resolve(Response.json({ username: 'demo', roles: ['Admin'], csrf_token: crypto.randomUUID() }))
    if (url === '/api/health') return Promise.resolve(Response.json({ status: 'ok' }))
    if (url.endsWith('/cancel')) return Promise.resolve(Response.json({ ...running, status: 'stopped' }))
    if (url === '/api/admin/access-test') return Promise.resolve(Response.json({ run: null }))
    return Promise.resolve(Response.json({ run: running }))
  })
  await screen.findByText('Checking question 3 of 26…')
  expect((screen.getByRole('button', { name: 'Run quick check' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await screen.findByText('Stopped after 2 of 26 questions.')
})

test('shows the server conflict detail', async () => {
  const request = setup(null)
  await screen.findByText('No leak check has run yet.')
  request.mockImplementation((url, options) => url === '/api/admin/leak-check' && options?.method === 'POST'
    ? Promise.resolve(Response.json({ detail: 'A leak check is already running.' }, { status: 409 }))
    : noAccessRun(url) ?? Promise.resolve(Response.json({ run: null })))
  fireEvent.click(screen.getByRole('button', { name: 'Run full check' }))
  expect((await screen.findByRole('alert')).textContent).toContain('A leak check is already running.')
})

test('polls a running full check until it finishes and ignores content fields', async () => {
  const running = { ...run, kind: 'full', status: 'running', finished_at: null, model: 'qwen2.5:7b', done: 2, summary: { pass: 2, leak: 0, right: 2, wrong: 0 } }
  const complete = { ...running, status: 'done', done: 26, results: [{ ...row, outcome: 'right', answer: 'private answer', text: 'private excerpt' }] }
  const request = setup(running)
  let polls = 0
  request.mockImplementation(url => {
    if (url === '/api/me') return Promise.resolve(Response.json({ username: 'demo', roles: ['Admin'], csrf_token: crypto.randomUUID() }))
    if (url === '/api/health') return Promise.resolve(Response.json({ status: 'ok' }))
    if (url === '/api/admin/access-test') return Promise.resolve(Response.json({ run: null }))
    polls += 1
    return Promise.resolve(Response.json({ run: polls === 1 ? running : complete }))
  })
  await screen.findByText('Checking question 3 of 26…')
  await waitFor(() => expect(screen.getAllByText('As expected').length).toBeGreaterThan(0), { timeout: 5000 })
  expect(screen.queryByText('private answer')).toBeNull()
  expect(screen.queryByText('private excerpt')).toBeNull()
  const finishedPolls = polls
  await new Promise(resolve => setTimeout(resolve, 3200))
  expect(polls).toBe(finishedPolls)
}, 10000)

test('the demo section says what is missing instead of offering a run', async () => {
  const reason = 'The demo leak check needs all 17 numbered demo files. Missing or renamed: 05, 11. Restore them with python -m scripts.setup_demo, or use the Access self-test below.'
  setup(run, 'Admin', reason)
  const demo = await screen.findByRole('region', { name: 'Demo leak check (26 questions)' })
  expect(await within(demo).findByText(`Not available: ${reason}`)).toBeTruthy()
  expect(within(demo).queryByRole('button', { name: 'Run quick check' })).toBeNull()
  expect(within(demo).queryByText('26 of 26 passed')).toBeNull()
  const selfTest = screen.getByRole('region', { name: 'Access self-test' })
  expect((within(selfTest).getByRole('button', { name: 'Run access self-test' }) as HTMLButtonElement).disabled).toBe(false)
})

test('access self-test runs in the background and lists failures by user and path only', async () => {
  const base = { id: 9, started_at: '2026-12-21T10:00:00+00:00', finished_at: null, started_by: 'admin', users: 0, files: 0, queries: 0, failures: [] }
  const failure = { user: 'rohan', folder: 'HR/Reviews', name: '06_Performance_Review_2026_Rohan_Mehta.pdf', check: 'file', text: 'private excerpt' }
  const done = { ...base, status: 'done', finished_at: '2026-12-21T10:00:05+00:00', users: 4, files: 17, queries: 88, failures: [failure] }
  const request = setup(null)
  let state: unknown = null
  request.mockImplementation((url: string, options?: RequestInit) => {
    if (url === '/api/me') return Promise.resolve(Response.json({ username: 'demo', roles: ['Admin'], csrf_token: crypto.randomUUID() }))
    if (url === '/api/health') return Promise.resolve(Response.json({ status: 'ok' }))
    if (url === '/api/admin/access-test' && options?.method === 'POST') { state = done; return Promise.resolve(Response.json({ ...base, status: 'running' }, { status: 202 })) }
    if (url === '/api/admin/access-test') return Promise.resolve(Response.json({ run: state }))
    return Promise.resolve(Response.json({ run: null, demo_unavailable: null }))
  })
  const selfTest = await screen.findByRole('region', { name: 'Access self-test' })
  expect(within(selfTest).getByText(/fails if a result comes from a file that user may not read/)).toBeTruthy()
  await within(selfTest).findByText('The access self-test has not run yet.')
  fireEvent.click(within(selfTest).getByRole('button', { name: 'Run access self-test' }))
  expect(await within(selfTest).findByText('Checking every user and file…')).toBeTruthy()
  await within(selfTest).findByText('Fail', {}, { timeout: 5000 })
  expect(within(selfTest).getByText('4 users, 17 files, 88 searches · 1 failure')).toBeTruthy()
  const table = within(selfTest).getByRole('table', { name: 'Access self-test failures' })
  expect(within(table).getByText('HR/Reviews/06_Performance_Review_2026_Rohan_Mehta.pdf')).toBeTruthy()
  expect(within(table).getByText('rohan')).toBeTruthy()
  expect(screen.queryByText('private excerpt')).toBeNull()
  expect(request.mock.calls.some(([url, options]) => url === '/api/admin/access-test' && options?.method === 'POST')).toBe(true)
}, 10000)
