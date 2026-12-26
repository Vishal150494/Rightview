import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

const identity = { username: 'demo', roles: [], csrf_token: crypto.randomUUID() }
const denied = () => Response.json({}, { status: 401 })
const ok = () => Response.json({ status: 'ok' })

function start(me: Response, path = '/') {
  history.replaceState(null, '', path)
  const request = vi.fn().mockResolvedValueOnce(me)
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => url === '/api/upload/folders' ? Promise.resolve(Response.json([]))
    : url === '/api/me/access-map' ? Promise.resolve(Response.json({ admin: false, lit: [] }))
    : url === '/api/history' ? Promise.resolve(Response.json({ username: identity.username, entries: [], has_more: false })) : request(url, init))
  render(<App />)
  return request
}

afterEach(() => {
  cleanup()
  localStorage.clear()
  document.documentElement.classList.remove('dark')
  vi.unstubAllGlobals()
})

test('password visibility toggles and resets after login', async () => {
  start(denied()).mockResolvedValueOnce(denied())
  const password = await screen.findByLabelText('Password') as HTMLInputElement
  expect(screen.getByText(/^Every folder with files you can read is lit\./)).toBeTruthy()
  const show = screen.getByRole('button', { name: 'Show password' })
  expect(password.type).toBe('password')
  expect(show.querySelector('svg')).not.toBeNull()
  fireEvent.click(show)
  expect(password.type).toBe('text')
  expect(screen.getByRole('button', { name: 'Hide password' }).getAttribute('aria-pressed')).toBe('true')
  await submit()
  await screen.findByRole('alert')
  expect(password.type).toBe('password')
})

async function submit() {
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: identity.username } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: crypto.randomUUID() } })
  const button = screen.getByRole('button', { name: 'Log in' })
  fireEvent.click(button)
  return button
}

test('redirects to login, disables pending submit and keeps the session in memory', async () => {
  const request = start(denied(), '/private')
  let finish!: (response: Response) => void
  request.mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve })).mockResolvedValueOnce(ok())
  const button = await submit()
  expect(location.pathname).toBe('/login')
  expect(button.hasAttribute('disabled')).toBe(true)
  finish(Response.json(identity))
  await screen.findByText(identity.username)
  expect(location.pathname).toBe('/')
  expect(localStorage.length + sessionStorage.length).toBe(0)
  const [url, options] = request.mock.calls[1]
  expect(url).toBe('/api/login')
  expect(options.method).toBe('POST')
  expect(new Headers(options.headers).get('content-type')).toBe('application/json')
  expect(new Headers(options.headers).has('X-CSRF-Token')).toBe(false)
  expect(JSON.parse(options.body).username).toBe(identity.username)
})

test.each([
  [401, 'Wrong username or password'],
  [429, 'Too many attempts. Try again in a minute.'],
  [0, "Can't reach Rightview right now"],
] as const)('handles login failure %i', async (status, message) => {
  const request = start(denied())
  if (status) request.mockResolvedValueOnce(new Response('unexpected body', { status }))
  else request.mockRejectedValueOnce(new Error('offline'))
  await submit()
  expect((await screen.findByRole('alert')).textContent).toContain(message)
})

test('disables keyboard corrections and trims the username before login', async () => {
  const request = start(denied()).mockResolvedValueOnce(denied())
  const username = await screen.findByLabelText('Username')
  expect(username.getAttribute('autocapitalize')).toBe('none')
  expect(username.getAttribute('autocorrect')).toBe('off')

  fireEvent.change(username, { target: { value: ' ananya ' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: crypto.randomUUID() } })
  fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
  await screen.findByRole('alert')

  const [url, options] = request.mock.calls[1]
  expect(url).toBe('/api/login')
  expect(JSON.parse(options.body).username).toBe('ananya')
})

test('restores the session and redirects from login to the healthy home page', async () => {
  const request = start(Response.json(identity), '/login').mockResolvedValueOnce(ok())
  await screen.findByText('Server status: ok')
  expect(location.pathname).toBe('/')
  expect(request.mock.calls[0][0]).toBe('/api/me')
  for (const [, options] of request.mock.calls) {
    expect(options.credentials).toBe('same-origin')
    expect(new Headers(options.headers).has('X-CSRF-Token')).toBe(false)
  }
})

test('shows unavailable when health fails', async () => {
  start(Response.json(identity)).mockRejectedValueOnce(new Error('offline'))
  await screen.findByText('Server status: unavailable')
})

test.each([true, false])('logout clears the layout even on failure (success %s)', async success => {
  const request = start(Response.json(identity)).mockResolvedValueOnce(ok())
  if (success) request.mockResolvedValueOnce(ok())
  else request.mockRejectedValueOnce(new Error('offline'))
  await screen.findByText('Server status: ok')
  fireEvent.click(screen.getByRole('button', { name: 'Log out' }))
  await screen.findByLabelText('Username')
  expect(location.pathname).toBe('/login')
  const [url, options] = request.mock.calls[2]
  expect(url).toBe('/api/logout')
  expect(options.method).toBe('POST')
  expect(new Headers(options.headers).get('X-CSRF-Token') === identity.csrf_token).toBe(true)
})

test('a later 401 returns to login', async () => {
  start(Response.json(identity)).mockResolvedValueOnce(denied())
  await screen.findByLabelText('Username')
  await waitFor(() => expect(location.pathname).toBe('/login'))
})

test('unknown protected page links home', async () => {
  start(Response.json(identity), '/missing').mockResolvedValueOnce(ok())
  await screen.findByText('Page not found')
  expect(screen.getByRole('link', { name: 'Back home' }).getAttribute('href')).toBe('/')
})

test.each([
  ['meera', ['HR'], [{ folder: 'HR', everyone: false, readers: ['meera'] }], true],
  ['rohan', ['Employee'], [], false],
  ['admin', ['Admin'], [], false],
] as const)('shows upload navigation according to available folders for %s', async (username, roles, folders, visible) => {
  history.replaceState(null, '', '/')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username, roles, csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json(folders)
    if (url === '/api/admin/status') return Response.json({ rules_valid: true, counts: {}, files: [] })
    if (url === '/api/admin/users') return Response.json({ users: [], roles: [] })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  await screen.findByText(username)
  if (visible) expect(await screen.findByRole('link', { name: 'Uploads' })).toBeTruthy()
  else { await screen.findByText(/Server status:/); expect(screen.queryByRole('link', { name: 'Uploads' })).toBeNull() }
})

test('users with no add folders see page not found at upload', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url === '/api/me' ? Response.json({ username: 'rohan', roles: ['Employee'], csrf_token: crypto.randomUUID() }) : url === '/api/upload/folders' ? Response.json([]) : Response.json({ status: 'ok' })))
  render(<App />)
  expect(await screen.findByText('Page not found')).toBeTruthy()
})


test('rail controls store preferences only when pressed', async () => {
  start(Response.json(identity)).mockResolvedValueOnce(ok())
  const chat = await screen.findByRole('link', { name: 'Chat' })
  expect(chat.getAttribute('aria-current')).toBe('page')
  expect(localStorage.length).toBe(0)
  const collapse = screen.getByRole('button', { name: 'Collapse sidebar' })
  expect(collapse.getAttribute('aria-expanded')).toBe('true')
  expect(collapse.getAttribute('title')).toBe('Collapse sidebar')
  expect(screen.getByRole('button', { name: 'Log out' }).getAttribute('title')).toBeNull()
  fireEvent.click(collapse)
  const expand = screen.getByRole('button', { name: 'Expand sidebar' })
  expect(expand.getAttribute('aria-expanded')).toBe('false')
  expect(expand.getAttribute('title')).toBe('Expand sidebar')
  expect(screen.getByRole('button', { name: 'Switch to dark theme' }).getAttribute('title')).toBe('Switch to dark theme')
  expect(screen.getByRole('button', { name: 'Log out' }).getAttribute('title')).toBe('Log out')
  expect(localStorage.getItem('rightview-rail')).toBe('collapsed')
  fireEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }))
  expect(document.documentElement.classList.contains('dark')).toBe(true)
  expect(localStorage.getItem('rightview-theme')).toBe('dark')
  fireEvent.click(screen.getByRole('button', { name: 'Switch to light theme' }))
  expect(document.documentElement.classList.contains('dark')).toBe(false)
})

test('desktop rail stays pinned to the viewport while the page scrolls', async () => {
  start(Response.json(identity)).mockResolvedValueOnce(ok())
  const rail = (await screen.findByRole('button', { name: 'Log out' })).closest('aside')!
  expect(rail.className).toMatch(/\bsticky\b/)
  expect(rail.className).toMatch(/\btop-0\b/)
  expect(rail.className).toMatch(/\bh-svh\b/)
  expect(rail.firstElementChild!.className).toMatch(/\boverflow-y-auto\b/)
})

test('admin pages load on demand behind a loading status', async () => {
  history.replaceState(null, '', '/admin/users')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'admin', roles: ['Admin'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/users') return Response.json({ users: [], roles: [] })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  expect(await screen.findByRole('heading', { name: 'Users' })).toBeTruthy()
})

test('mobile drawer opens and closes', async () => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  fireEvent(window, new Event('resize'))
  start(Response.json(identity)).mockResolvedValueOnce(ok())
  const menu = await screen.findByRole('button', { name: 'Open menu' })
  fireEvent.click(menu)
  expect(screen.getByRole('dialog')).toBeTruthy()
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  fireEvent.click(menu)
  fireEvent.click(screen.getByRole('button', { name: 'Close menu' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024 })
  fireEvent(window, new Event('resize'))
})

test('every user can change their own password from the rail', async () => {
  history.replaceState(null, '', '/')
  const [current, next] = [crypto.randomUUID(), crypto.randomUUID()]
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([])
    if (url === '/api/me/password') {
      const body = JSON.parse(init.body as string)
      return body.current_password === current ? Response.json({ status: 'ok' })
        : Response.json({ detail: 'Your current password is not right.' }, { status: 400 })
    }
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  const button = await screen.findByRole('button', { name: 'Change password' })
  const logOut = screen.getByRole('button', { name: 'Log out' })
  expect(button.compareDocumentPosition(logOut) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  fireEvent.click(button)
  const dialog = await screen.findByRole('dialog', { name: 'Change password' })
  const fill = (current: string, next: string, confirm = next) => {
    fireEvent.change(screen.getByLabelText('Current password'), { target: { value: current } })
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: next } })
    fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: confirm } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Change password' }))
  }
  fill(current, 'short')
  expect(await within(dialog).findByText('Use at least 12 characters.')).toBeTruthy()
  fill(current, next, next + 'x')
  expect(await within(dialog).findByText('The new passwords do not match.')).toBeTruthy()
  expect(request.mock.calls.some(([url]) => url === '/api/me/password')).toBe(false)
  fill(next, next)
  expect(await within(dialog).findByText('Your current password is not right.')).toBeTruthy()
  fill(current, next)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(screen.getByText('Password changed. Your other sessions were signed out.')).toBeTruthy()
  const call = request.mock.calls.filter(([url]) => url === '/api/me/password').at(-1)!
  expect(new Headers(call[1].headers).get('X-CSRF-Token')).toBe(identity.csrf_token)
  expect(localStorage.length + sessionStorage.length).toBe(0)
})
