import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from './App'

const row = { n: 1, group: 'headline', user: 'rohan', question: 'How many earned leave days do I get per year?', expected: 'answer', leak: false, reasons: [], files: [], outcome: null }
const run = { id: 1, kind: 'quick', status: 'done', started_at: '2026-12-16T16:31:37.352906+00:00', finished_at: '2026-12-16T16:31:37.734945+00:00', started_by: 'admin', model: null, excerpts: 3, done: 26, total: 26, summary: { pass: 26, leak: 0, right: null, wrong: null }, results: [row] }

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function setup(initial: unknown, role = 'Admin') {
  history.replaceState(null, '', '/admin/leaks')
  const request = vi.fn((url: string, options?: RequestInit) => {
    if (url === '/api/me') return Promise.resolve(Response.json({ username: 'demo', roles: [role], csrf_token: crypto.randomUUID() }))
    if (url === '/api/health') return Promise.resolve(Response.json({ status: 'ok' }))
    if (url === '/api/upload/folders') return Promise.resolve(Response.json([]))
    if (url === '/api/admin/leak-check' && options?.method === 'POST') return Promise.resolve(Response.json(run))
    return Promise.resolve(Response.json({ run: initial }))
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
    : Promise.resolve(Response.json({ run: null })))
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
