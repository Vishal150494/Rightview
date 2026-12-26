import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { components } from './api/schema'
import App from './App'

const identity = { username: 'admin', roles: ['Admin'], csrf_token: crypto.randomUUID() }
const entry: components['schemas']['AuditEntry'] = { id: 12, occurred_at: '2026-12-11T00:00:00Z', username: 'admin', action: 'question', folder: null, name: null, new_folder: null, question: '<img src=x>', outcome: 'answered', sent_files: [], cited_files: [], details: null, file_id: null, personal: null, scope_file_count: null, excluded_chunk_count: null, below_floor_count: null }

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('audit pages, filters and clears with confirmation', async () => {
  history.replaceState(null, '', '/admin/audit')
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ users: [{ username: 'admin', roles: ['Admin'], employee_folder: null }], folders: [], files: [] })
    if (url === '/api/admin/audit/clear') return Response.json({ deleted: 2 })
    if (url.startsWith('/api/admin/audit?')) {
      const params = new URLSearchParams(url.split('?')[1])
      return Response.json(params.has('before') ? { entries: [{ ...entry, id: 5, question: 'older' }], next_before: null } : { entries: [entry], next_before: 12 })
    }
    throw new Error(`Unexpected ${url} ${init.method}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  expect((await screen.findAllByText('<img src=x>')).length).toBeGreaterThan(0)
  expect(screen.getByRole('columnheader', { name: '#' })).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Clear log' }).closest('header')).toBeTruthy()
  expect(screen.getAllByText('question').some(element => element.className.includes('bg-secondary'))).toBe(true)
  expect(document.querySelector('table img')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
  expect((await screen.findAllByText('older')).length).toBeGreaterThan(0)
  expect(request.mock.calls.some(([url]) => url.includes('before=12'))).toBe(true)
  fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'question' } })
  await waitFor(() => expect(request.mock.calls.some(([url]) => url.includes('action=question'))).toBe(true))
  expect((await screen.findByRole('button', { name: 'Clear log' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('User'), { target: { value: 'admin' } })
  await waitFor(() => expect(request.mock.calls.some(([url]) => url.includes('username=admin'))).toBe(true))
  fireEvent.change(screen.getByLabelText('User'), { target: { value: '' } })
  fireEvent.change(screen.getByLabelText('Action'), { target: { value: '' } })
  await waitFor(() => expect((screen.getByRole('button', { name: 'Clear log' }) as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByRole('button', { name: 'Clear log' }))
  expect(screen.getByText("Delete the whole log up to the newest entry shown, except questions still being answered? This can't be undone.")).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Confirm clear' }))
  expect(await screen.findByText('Deleted 2 entries')).toBeTruthy()
  const clear = request.mock.calls.find(([url]) => url === '/api/admin/audit/clear')!
  expect(JSON.parse(clear[1].body as string)).toEqual({ up_to_id: 12 })
})

test('empty audit distinguishes filters', async () => {
  history.replaceState(null, '', '/admin/audit')
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ users: [], folders: [], files: [] })
    return Response.json({ entries: [], next_before: null })
  })
  render(<App />)
  expect(await screen.findByText('No audit entries yet.')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'question' } })
  expect(await screen.findByText('No results found.')).toBeTruthy()
})

test('renders audit action details', async () => {
  history.replaceState(null, '', '/admin/audit')
  const rows = [
    { action: 'override_set', details: { before: null, after: ['role:HR'] } },
    { action: 'override_remove', details: { before: ['role:HR'] } },
    { action: 'rules_reload', details: { ok: true, folders: [{ folder: 'HR', readers_before: [], readers_after: [], adders_before: [], adders_after: [] }, { folder: 'Finance', readers_before: [], readers_after: [], adders_before: [], adders_after: [] }], files: [{ file_id: 1, folder: 'HR', name: 'a', readers_before: [], readers_after: [] }, { file_id: 2, folder: 'HR', name: 'b', readers_before: [], readers_after: [] }, { file_id: 3, folder: 'HR', name: 'c', readers_before: [], readers_after: [] }] } },
    { action: 'rules_reload', details: { ok: false } },
    { action: 'audit_clear', details: { deleted: 3, up_to_id: 7 } },
    { action: 'remove', details: { override: ['everyone'] } },
    { action: 'delete', details: { override: [] } },
    { action: 'folder', details: { readers: ['meera'], adders: ['meera'], everyone: false } },
    { action: 'move', details: { custom: 'value' }, folder: 'HR', name: 'a.pdf', new_folder: 'Finance' },
  ].map((row, index) => ({ ...entry, ...row, id: 20 - index, question: null }))
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ users: [], folders: [], files: [] })
    return Response.json({ entries: rows, next_before: null })
  })
  render(<App />)
  for (const text of ['folder rule → HR', 'removed HR', 'ok, 2 folders and 3 files changed', 'failed', 'deleted 3 entries up to #7', 'override was Everyone', 'override was Nobody', 'created: files placed directly here can be read by meera. Can add: meera', 'HR/a.pdf → Finance', '{"custom":"value"}']) {
    expect((await screen.findAllByText(text)).length).toBeGreaterThan(0)
  }
})

test('audit remains usable when access map is unavailable', async () => {
  history.replaceState(null, '', '/admin/audit')
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ detail: 'invalid' }, { status: 409 })
    return Response.json({ entries: [entry], next_before: null })
  })
  render(<App />)
  expect((await screen.findAllByText('<img src=x>')).length).toBeGreaterThan(0)
  await waitFor(() => expect(screen.getByRole('option', { name: 'admin' })).toBeTruthy())
  expect(screen.queryByRole('alert')).toBeNull()
})

test('audit 503 displays the unavailable message', async () => {
  history.replaceState(null, '', '/admin/audit')
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ users: [], folders: [], files: [] })
    return Response.json({ detail: 'unavailable' }, { status: 503 })
  })
  render(<App />)
  expect(await screen.findByText('Audit log unavailable')).toBeTruthy()
})

test('download log offers the last 30 local days and sends them as UTC instants', async () => {
  // Node reads TZ when it changes; the test runs in Node, so set the browser's time zone this way.
  const env = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env
  const zone = env.TZ
  env.TZ = 'Asia/Kolkata'
  // 05:00 on Dec 22 in India is still Dec 21 in UTC: the dialog follows the local calendar.
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-21T23:30:00Z') })
  history.replaceState(null, '', '/admin/audit')
  const request = vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/access-map') return Response.json({ users: [], folders: [], files: [] })
    if (url.startsWith('/api/admin/audit?')) return Response.json({ entries: [{ ...entry, id: 13, action: 'export', question: null, outcome: null, details: { start: '2026-11-23', end: '2026-12-22', rows: 4 } }], next_before: null })
    throw new Error(`Unexpected ${url}`)
  })
  vi.stubGlobal('fetch', request)
  const query = (href: string | null) => { const out: Record<string, string> = {}; new URL(href!, 'http://x').searchParams.forEach((value, key) => { out[key] = value }); return out }
  try {
    render(<App />)
    expect(await screen.findByText('2026-11-23 to 2026-12-22, 4 rows')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Download log' }))
    const dialog = await screen.findByRole('dialog', { name: 'Download log' })
    expect(dialog.textContent).toContain('Days are in your time zone, like the times in the table.')
    const from = screen.getByLabelText('From') as HTMLInputElement
    const to = screen.getByLabelText('To') as HTMLInputElement
    expect([from.value, to.value]).toEqual(['2026-11-23', '2026-12-22'])
    const link = screen.getByRole('link', { name: 'Download CSV' })
    expect(link.getAttribute('href')!.startsWith('/api/admin/audit/export?')).toBe(true)
    expect(query(link.getAttribute('href'))).toEqual({
      start: '2026-11-22T18:30:00.000Z', end: '2026-12-22T18:29:59.999Z', label_start: '2026-11-23', label_end: '2026-12-22',
    })
    expect(link.hasAttribute('download')).toBe(true)
    fireEvent.change(from, { target: { value: '2026-12-23' } })
    expect(screen.getByRole('alert').textContent).toBe('From must be on or before To.')
    expect((screen.getByRole('button', { name: 'Download CSV' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(from, { target: { value: '2025-12-21' } })
    expect(screen.getByRole('alert').textContent).toBe('Choose at most 366 days.')
    fireEvent.change(from, { target: { value: '2025-12-22' } })
    expect(query(screen.getByRole('link', { name: 'Download CSV' }).getAttribute('href'))).toEqual({
      start: '2025-12-21T18:30:00.000Z', end: '2026-12-22T18:29:59.999Z', label_start: '2025-12-22', label_end: '2026-12-22',
    })
    expect(request.mock.calls.some(([url]) => url.startsWith('/api/admin/audit/export'))).toBe(false)
  } finally {
    vi.useRealTimers()
    if (zone === undefined) delete env.TZ
    else env.TZ = zone
  }
})
