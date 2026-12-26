import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { components } from './api/schema'
import App from './App'

type AccessMap = components['schemas']['AccessMap']
type AdminStatus = components['schemas']['AdminStatus']

const admin = { username: 'admin', roles: ['Admin'], csrf_token: crypto.randomUUID() }
const employee = { username: 'rohan', roles: ['Employee'], csrf_token: crypto.randomUUID() }

function fixtures() {
  const map: AccessMap = {
    folders: [
      { folder: 'Policies', read_from: 'Policies', read_grants: ['everyone'], readers: ['rohan', 'meera'], add_from: 'Policies', add_grants: ['role:HR'], adders: ['meera'], created_by: null },
      { folder: 'HR', read_from: 'HR', read_grants: ['role:HR'], readers: ['meera'], add_from: 'HR', add_grants: ['role:HR'], adders: ['meera'], created_by: null },
      { folder: 'HR/Payslips', read_from: 'HR', read_grants: ['role:HR'], readers: ['meera'], add_from: 'HR', add_grants: ['role:HR'], adders: ['meera'], created_by: null },
      { folder: 'Unmapped', read_from: null, read_grants: [], readers: [], add_from: null, add_grants: [], adders: [], created_by: null },
    ],
    files: [
      { file_id: 1, folder: 'Policies', name: 'handbook.pdf', status: 'ready', override: null, readers: ['rohan', 'meera'] },
      { file_id: 2, folder: 'HR/Payslips', name: 'slip.pdf', status: 'ready', override: ['role:HR'], readers: ['meera'] },
      { file_id: 3, folder: 'Unmapped', name: '<img src=x onerror=alert(1)>.pdf', status: 'missing', override: null, readers: [] },
    ],
    users: [
      { username: 'admin', roles: ['Admin'], employee_folder: null, full_name: null },
      { username: 'rohan', roles: ['Employee'], employee_folder: 'Rohan', full_name: 'Rohan Mehta' },
      { username: 'meera', roles: ['HR'], employee_folder: null, full_name: 'Meera Iyer' },
    ],
  }
  const status: AdminStatus = {
    rules_valid: true, rules_error: null, files: {}, startup: {},
    problems: [{ file_id: 3, folder: 'Unmapped', name: '<img src=x onerror=alert(1)>.pdf', status: 'missing' }],
  }
  return { map, status }
}

function start(path = '/admin', identity = admin, data = fixtures(), onRequest?: (url: string, init: RequestInit) => Response | Promise<Response> | undefined) {
  history.replaceState(null, '', path)
  const request = vi.fn(async (url: string, init: RequestInit) => {
    const handled = onRequest?.(url, init)
    if (handled) return handled
    if (url === '/api/me') return Response.json(identity)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/status') return Response.json(data.status)
    if (url === '/api/admin/access-map') return Response.json(data.map)
    if (url.startsWith('/api/admin/files/')) return Response.json(data.map.files[0])
    throw new Error(`Unexpected request: ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  return { request, ...data }
}

function calls(request: ReturnType<typeof vi.fn>, url: string) {
  return request.mock.calls.filter((call: [string, RequestInit]) => call[0] === url)
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('admin home redirects to access, has admin navigation and never renders chat', async () => {
  const { request } = start('/', admin)
  await screen.findByRole('heading', { name: 'Access map' })
  expect(screen.getByRole('heading', { name: 'Access', level: 1 })).toBeTruthy()
  expect(screen.getByText('4 folders, 3 files, 1 file-level overrides')).toBeTruthy()
  expect(location.pathname).toBe('/admin')
  expect(screen.getByRole('link', { name: 'Access' }).getAttribute('href')).toBe('/admin')
  expect(screen.getByRole('link', { name: 'Users' }).getAttribute('href')).toBe('/admin/users')
  expect(screen.getByRole('link', { name: 'Access' }).getAttribute('aria-current')).toBe('page')
  expect(screen.getByRole('link', { name: 'Audit' })).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Leak report' })).toBeTruthy()
  expect(screen.queryByText('Ask your documents')).toBeNull()
  await waitFor(() => expect(calls(request, '/api/admin/status')).toHaveLength(1))
  await waitFor(() => expect(calls(request, '/api/admin/access-map')).toHaveLength(1))
  expect(await screen.findByText('Server status: ok')).toBeTruthy()
})

test('admin login opens the access area', async () => {
  history.replaceState(null, '', '/login')
  const request = vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({}, { status: 401 })
    if (url === '/api/login') return Response.json(admin)
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/admin/status') return Response.json(fixtures().status)
    if (url === '/api/admin/access-map') return Response.json(fixtures().map)
    throw new Error(`Unexpected request: ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: admin.username } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: crypto.randomUUID() } })
  fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
  await screen.findByRole('heading', { name: 'Access map' })
  expect(screen.getByText('Who can read files placed directly in each folder. Admins never see what files say.')).toBeTruthy()
  expect(location.pathname).toBe('/admin')
  expect(screen.queryByText('Ask your documents')).toBeNull()
})

test.each(['/admin', '/admin/users', '/admin/audit', '/admin/other'])('non-admin sees 404 at %s with no admin requests', async path => {
  const { request } = start(path, employee)
  await screen.findByText('Page not found')
  expect(screen.getByRole('link', { name: 'Back home' }).getAttribute('href')).toBe('/')
  expect(request.mock.calls.some(([url]: [string, RequestInit]) => url.startsWith('/api/admin/'))).toBe(false)
  expect(screen.queryByRole('link', { name: 'Access' })).toBeNull()
})

test('non-admin home remains chat', async () => {
  start('/', employee)
  await screen.findByText('Ask your documents')
  expect(screen.queryByRole('link', { name: 'Users' })).toBeNull()
})

test('folder counts include descendants without matching sibling prefixes', async () => {
  const data = fixtures()
  data.map.files[0].name = '01_Leave_Policy_2026.pdf'
  data.map.files.push({ ...data.map.files[0], file_id: 4, name: 'two.pdf' }, { ...data.map.files[0], file_id: 5, name: 'three.pdf' },
    { ...data.map.files[0], file_id: 6, folder: 'HRX', name: 'other.pdf' })
  data.map.folders.push({ ...data.map.folders[1], folder: 'HRX' })
  start('/admin', admin, data)
  const policies = await screen.findByRole('button', { name: 'Folder Policies' })
  expect(policies.textContent).toContain('3 files')
  const hr = screen.getByRole('button', { name: 'Folder HR' })
  expect(hr.textContent).toContain('1 file')
  expect(hr.textContent).not.toContain('1 files')
  expect(hr.textContent).toContain('Override')
  fireEvent.click(policies)
  fireEvent.click(screen.getByRole('button', { name: '01_Leave_Policy_2026.pdf' }))
  expect(screen.getByRole('heading', { name: 'Policies/01_Leave_Policy_2026.pdf' })).toBeTruthy()
})

test('reload confirms, sends CSRF, and reports reader changes', async () => {
  const data = fixtures()
  const { request } = start('/admin', admin, data, url => url === '/api/admin/rules/reload'
    ? Response.json({ ok: true, error: null, folders: [{ folder: 'Policies', readers_before: ['rohan'], readers_after: ['meera'], adders_before: [], adders_after: [] }], files: [{ file_id: 1, folder: 'Policies', name: 'handbook.pdf', readers_before: ['rohan'], readers_after: ['meera'] }] }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Reload rules' }))
  expect(screen.getByText("Reload the folder rules from the settings file? If the file has an error, nobody can read or add files until it's fixed.")).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel reload' }))
  expect(calls(request, '/api/admin/rules/reload')).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'Reload rules' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm reload' }))
  expect(await screen.findByText('Rules reloaded.')).toBeTruthy()
  expect(screen.getByText('Policies: 1 gained read access, 1 lost read access')).toBeTruthy()
  fireEvent.click(screen.getByText('Policies: 1 gained read access, 1 lost read access'))
  expect(screen.getByText('Can now read files placed directly here: meera')).toBeTruthy()
  expect(screen.getByText('Can no longer read files placed directly here: rohan')).toBeTruthy()
  expect(screen.getByText('Files affected (1): handbook.pdf')).toBeTruthy()
  expect(new Headers(calls(request, '/api/admin/rules/reload')[0][1].headers).get('X-CSRF-Token')).toBe(admin.csrf_token)
})

test('failed reload shows error and refreshes status', async () => {
  const { request } = start('/admin', admin, fixtures(), url => url === '/api/admin/rules/reload'
    ? Response.json({ ok: false, error: 'Invalid rules', folders: [], files: [] }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Reload rules' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm reload' }))
  expect(await screen.findByText('Invalid rules')).toBeTruthy()
  await waitFor(() => expect(calls(request, '/api/admin/status').length).toBeGreaterThan(1))
})

test('reload report groups sorted folders and file-only changes with wrapped text', async () => {
  const folder = (name: string, before: string[], after: string[], addBefore: string[], addAfter: string[]) => ({
    folder: name, readers_before: before, readers_after: after, adders_before: addBefore, adders_after: addAfter,
  })
  const report: components['schemas']['RulesReport'] = { ok: true, error: null,
    folders: [folder('Loss', ['a'], [], [], []), folder('Gain', [], ['b'], [], []), folder('Mixed', ['a'], ['b'], ['c'], [])],
    files: [{ file_id: 7, folder: 'Other', name: 'a-very-long-file-name.pdf', readers_before: [], readers_after: ['b'] }],
  }
  start('/admin', admin, fixtures(), url => url === '/api/admin/rules/reload' ? Response.json(report) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Reload rules' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm reload' }))
  await screen.findByText('Rules reloaded.')
  expect(screen.getByText('3 folders changed.')).toBeTruthy()
  const rows = Array.from(document.querySelectorAll('details'))
  expect(rows.map(row => row.querySelector('summary')?.textContent)).toEqual([
    'Gain: 1 gained read access', 'Loss: 1 lost read access', 'Mixed: 1 gained read access, 1 lost read access, 1 lost add access', 'Other: Files affected',
  ])
  expect(rows.every(row => !row.open && row.className.includes('overflow-wrap:anywhere'))).toBe(true)
  fireEvent.click(screen.getByText('Other: Files affected'))
  expect(screen.getByText('Files affected (1): a-very-long-file-name.pdf')).toBeTruthy()
})

test('every open folder describes its direct rule and names inherited sources', async () => {
  const data = fixtures()
  const rule = { ...data.map.folders[1], folder: 'Finance', read_from: 'Finance', add_from: 'Finance', read_grants: ['role:Finance'], add_grants: ['role:Finance'] }
  data.map.folders.push(rule, { ...rule, folder: 'Finance/Own', read_from: 'Finance/Own' }, { ...rule, folder: 'Finance/Contracts' },
    { ...rule, folder: 'Finance/Contracts/Current', add_from: 'Finance/Contracts' })
  start('/admin', admin, data)
  fireEvent.click(await screen.findByRole('button', { name: 'Folder Finance' }))
  fireEvent.click(screen.getByRole('button', { name: 'Folder Own' }))
  expect(screen.getByText('Files placed directly in this folder: Finance can read. Finance can add. Add rule from Finance.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Folder Contracts' }))
  fireEvent.click(screen.getByRole('button', { name: 'Folder Current' }))
  expect(screen.getByText('Files placed directly in this folder: Finance can read. Finance can add.')).toBeTruthy()
  expect(screen.getByText('Files placed directly in this folder: Finance can read. Finance can add. Rule from Finance.')).toBeTruthy()
  expect(screen.getByText('Files placed directly in this folder: Finance can read. Finance can add. Read rule from Finance. Add rule from Finance/Contracts.')).toBeTruthy()
  expect(screen.queryByText('Varies inside')).toBeNull()
})

test.each([
  ['broader subfolder', 'HR', ['meera', 'rohan', 'ananya'], true, false, true],
  ['private subfolder', 'Policies', ['meera'], false, true, true],
  ['file override adding readers', 'HR', ['meera', 'ananya', 'rohan'], true, false, false],
  ['file override removing readers', 'Policies', ['meera'], false, true, false],
] as const)('flags a %s even with the folder closed', async (_, path, readers, broader, narrower, subfolder) => {
  const data = fixtures()
  const parent = data.map.folders.find(folder => folder.folder === path)!
  if (subfolder) {
    data.map.folders.push({ ...parent, folder: `${path}/Private`, readers: [...readers], adders: ['rohan'] })
  } else {
    data.map.files.push({ ...data.map.files[0], file_id: 4, folder: path, name: 'override.pdf',
      readers: [...readers], override: readers.map(name => `user:${name}`) })
  }
  start('/admin', admin, data)
  const button = await screen.findByRole('button', { name: `Folder ${path}` })
  expect(button.getAttribute('aria-expanded')).toBe('false')
  expect(within(button.closest('tr')!).getByText('Varies inside')).toBeTruthy()
  fireEvent.click(button)
  expect(!!screen.queryByText('Some files or subfolders inside can also be read by: ananya, rohan.')).toBe(broader)
  expect(!!screen.queryByText('Some files or subfolders inside are closed to some of these readers.')).toBe(narrower)
  expect(!!screen.queryByText('Other people can add files in some subfolders.')).toBe(subfolder)
})

test('reload shows a 503 server message', async () => {
  start('/admin', admin, fixtures(), url => url === '/api/admin/rules/reload'
    ? Response.json({ detail: 'Rules service unavailable' }, { status: 503 }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Reload rules' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm reload' }))
  expect(await screen.findByText('Rules service unavailable')).toBeTruthy()
})

test('invalid banner can reload and reports no access changes', async () => {
  const data = fixtures()
  data.status.rules_valid = false
  start('/admin', admin, data, url => {
    if (url === '/api/admin/rules/reload') {
      data.status.rules_valid = true
      return Response.json({ ok: true, error: null, folders: [], files: [] })
    }
  })
  const banner = await screen.findByRole('alert')
  fireEvent.click(within(banner).getByRole('button', { name: 'Reload rules' }))
  fireEvent.click(within(banner).getByRole('button', { name: 'Confirm reload' }))
  expect(await screen.findByText('No access changes.')).toBeTruthy()
})

test('nested tree expands folders and top-level file readers take exactly two clicks', async () => {
  start()
  const policies = await screen.findByRole('button', { name: /Policies/ })
  expect(policies.getAttribute('aria-expanded')).toBe('false')
  expect(policies.textContent).toContain('1 file')
  expect(screen.queryByRole('button', { name: 'handbook.pdf' })).toBeNull()
  fireEvent.click(policies)
  expect(policies.getAttribute('aria-expanded')).toBe('true')
  expect(screen.getByText('Files placed directly in this folder: Everyone can read. HR can add.')).toBeTruthy()
  const handbook = screen.getByRole('button', { name: 'handbook.pdf' })
  expect(handbook.textContent).not.toContain('Override')
  expect(handbook.textContent).not.toContain('ready')
  fireEvent.click(handbook)
  expect(screen.getByText('rohan, meera')).toBeTruthy()
  expect(screen.getByText('Folder rule: Policies')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /HR$/ }))
  fireEvent.click(screen.getByRole('button', { name: /Payslips/ }))
  expect(screen.getByRole('button', { name: /slip.pdf/ })).toBeTruthy()
  expect(screen.getAllByText('Override').length).toBeGreaterThan(0)
  fireEvent.click(screen.getByRole('button', { name: /Unmapped/ }))
  expect(screen.getByText('No folder rule: nobody can read or add files here.')).toBeTruthy()
  expect(within(screen.getByRole('region', { name: 'Folders' }))
    .getByRole('button', { name: '<img src=x onerror=alert(1)>.pdf' }).textContent).toContain('missing')
})

test('file detail shows override and checked choices, but no Admin user choice', async () => {
  start()
  fireEvent.click(await screen.findByRole('button', { name: /HR$/ }))
  fireEvent.click(screen.getByRole('button', { name: /Payslips/ }))
  fireEvent.click(screen.getByRole('button', { name: /slip.pdf/ }))
  expect(screen.getByText('Override: HR')).toBeTruthy()
  expect((screen.getByRole('checkbox', { name: 'HR' }) as HTMLInputElement).checked).toBe(true)
  expect(screen.getByRole('checkbox', { name: 'Everyone' })).toBeTruthy()
  expect(screen.getByRole('checkbox', { name: 'Employee' })).toBeTruthy()
  expect(screen.getByRole('checkbox', { name: 'Finance' })).toBeTruthy()
  expect(screen.getByRole('checkbox', { name: 'Management' })).toBeTruthy()
  expect(screen.getByRole('checkbox', { name: 'rohan' })).toBeTruthy()
  expect(screen.queryByRole('checkbox', { name: 'admin' })).toBeNull()
})

test('override save sends exact checked grants and CSRF, then refreshes readers', async () => {
  const data = fixtures()
  const { request } = start('/admin', admin, data, (url, init) => {
    if (url === '/api/admin/files/1/override' && init.method === 'PUT') {
      data.map.files[0] = { ...data.map.files[0], override: ['role:Finance', 'user:rohan'], readers: ['rohan'] }
      return Response.json(data.map.files[0])
    }
  })
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Finance' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'rohan' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save override' }))
  await screen.findByText('Override saved')
  const [[, init]] = calls(request, '/api/admin/files/1/override')
  expect(init.method).toBe('PUT')
  expect(new Headers(init.headers).get('X-CSRF-Token')).toBe(admin.csrf_token)
  expect(JSON.parse(init.body as string)).toEqual({ grants: ['role:Finance', 'user:rohan'] })
  expect(await screen.findByText('Readers now: rohan')).toBeTruthy()
  expect(calls(request, '/api/admin/access-map').length).toBeGreaterThan(1)
  expect(calls(request, '/api/admin/status').length).toBeGreaterThan(1)
})

test('hide needs inline confirmation and sends empty grants', async () => {
  const { request } = start()
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  fireEvent.click(screen.getByRole('button', { name: 'Hide from everyone' }))
  expect(screen.getByText('Nobody will be able to read this file, including its owner.')).toBeTruthy()
  expect(calls(request, '/api/admin/files/1/override')).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'Confirm hide' }))
  await waitFor(() => expect(calls(request, '/api/admin/files/1/override')).toHaveLength(1))
  expect(JSON.parse(calls(request, '/api/admin/files/1/override')[0][1].body)).toEqual({ grants: [] })
})

test('override buttons stay disabled while a save is pending', async () => {
  let finish!: (response: Response) => void
  start('/admin', admin, fixtures(), (url, init) => {
    if (url === '/api/admin/files/1/override' && init.method === 'PUT') {
      return new Promise<Response>(resolve => { finish = resolve })
    }
  })
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Finance' }))
  const save = screen.getByRole('button', { name: 'Save override' }) as HTMLButtonElement
  fireEvent.click(save)
  expect(save.disabled).toBe(true)
  expect((screen.getByRole('button', { name: 'Hide from everyone' }) as HTMLButtonElement).disabled).toBe(true)
  finish(Response.json(fixtures().map.files[0]))
  await screen.findByText('Override saved')
})

test('remove override sends DELETE only for an overridden file', async () => {
  const { request } = start()
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  expect((screen.getByRole('button', { name: 'Use folder rule instead' }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByText('No override is set')).toBeTruthy()
  expect(screen.getByText('Without an override, this file follows the folder rule: Everyone can read.')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: /HR$/ }))
  fireEvent.click(screen.getByRole('button', { name: /Payslips/ }))
  fireEvent.click(screen.getByRole('button', { name: /slip.pdf/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'HR' }))
  fireEvent.click(screen.getByRole('button', { name: 'Use folder rule instead' }))
  await screen.findByText('Override removed')
  expect(calls(request, '/api/admin/files/2/override')[0][1].method).toBe('DELETE')
  expect(new Headers(calls(request, '/api/admin/files/2/override')[0][1].headers).get('X-CSRF-Token')).toBe(admin.csrf_token)
})

test('422 beside editor preserves checked choices', async () => {
  const { request } = start('/admin', admin, fixtures(), (url, init) => {
    if (url === '/api/admin/files/1/override' && init.method === 'PUT') return Response.json({ detail: 'Invalid grant choice' }, { status: 422 })
  })
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Finance' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save override' }))
  expect(await screen.findByText('Invalid grant choice')).toBeTruthy()
  expect((screen.getByRole('checkbox', { name: 'Finance' }) as HTMLInputElement).checked).toBe(true)
  expect(calls(request, '/api/admin/files/1/override')).toHaveLength(1)
})

test('409 on status, map, or override displays the server message', async () => {
  const status = start('/admin', admin, fixtures(), url =>
    url === '/api/admin/status' ? Response.json({ detail: 'Rules are changing' }, { status: 409 }) : undefined)
  expect(await screen.findByText('Rules are changing')).toBeTruthy()
  expect(calls(status.request, '/api/admin/access-map')).toHaveLength(0)
  cleanup()

  start('/admin', admin, fixtures(), url =>
    url === '/api/admin/access-map' ? Response.json({ detail: 'Map is unavailable' }, { status: 409 }) : undefined)
  expect(await screen.findByText('Map is unavailable')).toBeTruthy()
  cleanup()

  start('/admin', admin, fixtures(), (url, init) =>
    url === '/api/admin/files/1/override' && init.method === 'PUT'
      ? Response.json({ detail: 'Rules changed' }, { status: 409 }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Finance' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save override' }))
  expect(await screen.findByText('Rules changed')).toBeTruthy()
})

test('file removal confirms, cancels, then deletes and clears detail', async () => {
  const data = fixtures()
  const { request } = start('/admin', admin, data, (url, init) => {
    if (url === '/api/admin/files/1' && init.method === 'DELETE') {
      data.map.files = data.map.files.filter(file => file.file_id !== 1)
      return Response.json({ status: 'removed' })
    }
  })
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  const detail = screen.getByRole('region', { name: 'File detail' })
  fireEvent.click(within(detail).getByRole('button', { name: 'Remove file' }))
  expect(screen.getByText("Remove handbook.pdf from Policies? This deletes the stored file and its search index. It can't be undone.")).toBeTruthy()
  fireEvent.click(within(detail).getByRole('button', { name: 'Cancel' }))
  expect(calls(request, '/api/admin/files/1')).toHaveLength(0)
  fireEvent.click(within(detail).getByRole('button', { name: 'Remove file' }))
  fireEvent.click(within(detail).getByRole('button', { name: 'Confirm remove file' }))
  await waitFor(() => expect(calls(request, '/api/admin/files/1')).toHaveLength(1))
  await waitFor(() => expect(screen.queryByText('Folder rule: Policies')).toBeNull())
  expect(calls(request, '/api/admin/files/1')[0][1].method).toBe('DELETE')
  expect(new Headers(calls(request, '/api/admin/files/1')[0][1].headers).get('X-CSRF-Token')).toBe(admin.csrf_token)
})

test('404 removal shows File not found and refreshes map', async () => {
  const { request } = start('/admin', admin, fixtures(), (url, init) =>
    url === '/api/admin/files/1' && init.method === 'DELETE' ? Response.json({ detail: 'gone' }, { status: 404 }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: /Policies/ }))
  fireEvent.click(screen.getByRole('button', { name: 'handbook.pdf' }))
  const detail = screen.getByRole('region', { name: 'File detail' })
  fireEvent.click(within(detail).getByRole('button', { name: 'Remove file' }))
  fireEvent.click(within(detail).getByRole('button', { name: 'Confirm remove file' }))
  expect(await screen.findByText('File not found')).toBeTruthy()
  await waitFor(() => expect(calls(request, '/api/admin/access-map').length).toBeGreaterThan(1))
})

test('invalid rules show banner and error without a tree or repeated map request', async () => {
  const data = fixtures()
  data.status.rules_valid = false
  data.status.rules_error = 'Bad folder rule'
  const { request } = start('/admin', admin, data)
  expect(await screen.findByText('Folder rules are invalid. Nobody can read or add files until a valid file loads.')).toBeTruthy()
  expect(screen.getByText('Bad folder rule')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /Policies/ })).toBeNull()
  expect(calls(request, '/api/admin/access-map')).toHaveLength(0)
})

test('problem list renders hostile name literally and selects the file in the tree', async () => {
  start()
  const problems = await screen.findByRole('region', { name: 'Problems' })
  const name = '<img src=x onerror=alert(1)>.pdf'
  expect(within(problems).getByText(/missing/)).toBeTruthy()
  expect(problems.querySelector('img')).toBeNull()
  fireEvent.click(within(problems).getByRole('button', { name: name }))
  expect(within(screen.getByRole('region', { name: 'File detail' })).getByText('Nobody')).toBeTruthy()
  expect(screen.getByRole('button', { name: /Unmapped/ }).getAttribute('aria-expanded')).toBe('true')
})

test('empty problem report says No problems', async () => {
  const data = fixtures()
  data.status.problems = []
  start('/admin', admin, data)
  expect(within(await screen.findByRole('region', { name: 'Problems' })).getByText('No problems')).toBeTruthy()
})

const usersPage = {
  users: [
    { username: 'admin', roles: ['Admin'], employee_folder: null, full_name: null },
    { username: 'rohan', roles: ['Employee'], employee_folder: 'Rohan', full_name: 'Rohan Mehta' },
  ],
  roles: ['Admin', 'Employee', 'Finance', 'HR'],
}

function startUsers(handle: (url: string, init: RequestInit) => Response | undefined = () => undefined) {
  return start('/admin/users', admin, fixtures(), (url, init) => handle(url, init) ?? (url === '/api/admin/users' ? Response.json(usersPage) : undefined))
}

test('users page lists accounts from the users endpoint', async () => {
  const { request } = startUsers()
  await screen.findByRole('heading', { name: 'Users' })
  const row = (await screen.findByRole('cell', { name: /rohan/ })).parentElement!
  expect(within(row).getByText('Rohan Mehta')).toBeTruthy()
  expect(within(row).getByRole('cell', { name: 'Roles:Employee' })).toBeTruthy()
  expect(within(row).getByRole('cell', { name: 'Employee folder:Rohan' })).toBeTruthy()
  expect(calls(request, '/api/admin/access-map')).toHaveLength(0)
})

test('admin adds a user with roles, other role and employee folder', async () => {
  const secret = crypto.randomUUID()
  const { request } = startUsers((url, init) => url === '/api/admin/users' && init.method === 'POST'
    ? Response.json({ username: 'kiran', roles: ['Employee', 'Sales'], employee_folder: 'Kiran', full_name: 'Kiran Nair' }, { status: 201 }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Add user' }))
  const dialog = within(await screen.findByRole('dialog', { name: 'Add user' }))
  const rule = 'Usernames use 2 to 32 lowercase letters, digits, _, . or -, start with a letter or digit and have no two dots in a row.'
  for (const bad of ['Kiran', '..', '.kiran', 'ki..ran', '_kiran']) {
    fireEvent.change(dialog.getByLabelText('Username'), { target: { value: bad } })
    fireEvent.click(dialog.getByRole('button', { name: 'Add user' }))
    expect(await dialog.findByText(rule)).toBeTruthy()
  }
  expect(calls(request, '/api/admin/users').filter((call: [string, RequestInit]) => call[1]?.method === 'POST')).toHaveLength(0)
  fireEvent.change(dialog.getByLabelText('Username'), { target: { value: 'kiran' } })
  fireEvent.change(dialog.getByLabelText('Full name'), { target: { value: 'Kiran Nair' } })
  expect(dialog.getAllByRole('checkbox').map(box => box.parentElement!.textContent)).toEqual(usersPage.roles)
  fireEvent.click(dialog.getByRole('checkbox', { name: 'Employee' }))
  fireEvent.change(dialog.getByLabelText('Other role'), { target: { value: 'Sales' } })
  fireEvent.change(dialog.getByLabelText('Employee folder (optional)'), { target: { value: 'Kiran' } })
  fireEvent.change(dialog.getByLabelText('Starting password'), { target: { value: 'short' } })
  fireEvent.change(dialog.getByLabelText('Confirm password'), { target: { value: 'short' } })
  fireEvent.click(dialog.getByRole('button', { name: 'Add user' }))
  expect(await dialog.findByText('Use at least 12 characters.')).toBeTruthy()
  fireEvent.change(dialog.getByLabelText('Starting password'), { target: { value: secret } })
  fireEvent.change(dialog.getByLabelText('Confirm password'), { target: { value: secret } })
  fireEvent.click(dialog.getByRole('button', { name: 'Add user' }))
  expect(await screen.findByText('Added kiran.')).toBeTruthy()
  const call = calls(request, '/api/admin/users').find(([, init]: [string, RequestInit]) => init.method === 'POST')!
  expect(JSON.parse(call[1].body as string)).toEqual({ username: 'kiran', full_name: 'Kiran Nair', roles: ['Employee', 'Sales'], employee_folder: 'Kiran', password: secret })
  expect(screen.queryByText(secret)).toBeNull()
})

test('admin resets a password and removes a user after confirming', async () => {
  const secret = crypto.randomUUID()
  const { request } = startUsers((url, init) => {
    if (url === '/api/admin/users/rohan/password' && init.method === 'POST') return Response.json({ status: 'ok' })
    if (url === '/api/admin/users/rohan' && init.method === 'DELETE') return Response.json({ status: 'ok' })
    return undefined
  })
  const trigger = await screen.findByRole('button', { name: 'Actions for rohan' })
  fireEvent.click(trigger)
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Reset password' }))
  const reset = within(await screen.findByRole('dialog', { name: 'Reset password for rohan' }))
  fireEvent.change(reset.getByLabelText('New password'), { target: { value: secret } })
  fireEvent.change(reset.getByLabelText('Confirm password'), { target: { value: secret } })
  fireEvent.click(reset.getByRole('button', { name: 'Reset password' }))
  expect(await screen.findByText('Password reset for rohan. They were signed out.')).toBeTruthy()
  expect(JSON.parse(calls(request, '/api/admin/users/rohan/password')[0][1].body)).toEqual({ password: secret })
  fireEvent.click(screen.getByRole('button', { name: 'Actions for rohan' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove user' }))
  const remove = within(await screen.findByRole('dialog', { name: 'Remove rohan?' }))
  expect(remove.getByText(/last holder of a custom role/)).toBeTruthy()
  expect(remove.getByText(/removed from file overrides that name them/)).toBeTruthy()
  expect(calls(request, '/api/admin/users/rohan')).toHaveLength(0)
  fireEvent.click(remove.getByRole('button', { name: 'Remove rohan' }))
  expect(await screen.findByText('Removed rohan.')).toBeTruthy()
  expect(calls(request, '/api/admin/users/rohan')[0][1].method).toBe('DELETE')
})

test('removing a user the rules file names shows the refusal in the dialog', async () => {
  const detail = 'rohan is named in folder_rules.yaml for: HR/Payslips/Rohan. Remove those grants and reload rules first.'
  startUsers((url, init) => url === '/api/admin/users/rohan' && init.method === 'DELETE'
    ? Response.json({ detail }, { status: 409 }) : undefined)
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for rohan' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove user' }))
  const remove = within(await screen.findByRole('dialog', { name: 'Remove rohan?' }))
  fireEvent.click(remove.getByRole('button', { name: 'Remove rohan' }))
  expect((await remove.findByRole('alert')).textContent).toBe(detail)
  expect(screen.queryByText('Removed rohan.')).toBeNull()
})

test('the signed-in admin has no Remove user item', async () => {
  startUsers()
  fireEvent.click(await screen.findByRole('button', { name: 'Actions for admin' }))
  expect(await screen.findByRole('menuitem', { name: 'Reset password' })).toBeTruthy()
  expect(screen.queryByRole('menuitem', { name: 'Remove user' })).toBeNull()
})


test('access table shows folder reader grants, counts and overrides', async () => {
  start()
  const table = await screen.findByRole('table', { name: 'Folders' })
  for (const heading of ['Folder', 'Readers', 'Files', 'Overrides']) expect(within(table).getByRole('columnheader', { name: heading })).toBeTruthy()
  const row = within(table).getByRole('button', { name: 'Folder Policies' }).closest('tr')!
  expect(within(row).getByText('Everyone').className).toContain('bg-warning-soft')
  expect(within(row).getByRole('cell', { name: '1 file' })).toBeTruthy()
  fireEvent.click(within(row).getByRole('button', { name: 'Folder Policies' }))
  fireEvent.click(within(table).getByRole('button', { name: 'handbook.pdf' }))
  expect(screen.getByRole('region', { name: 'File detail' })).toBeTruthy()
})

test('the folders table and the problems list scroll in their own boxes', async () => {
  start()
  const table = await screen.findByRole('table', { name: 'Folders' })
  expect(table.parentElement!.className).toContain('max-h-[min(50svh,520px)]')
  expect(table.parentElement!.className).toContain('overflow-auto')
  expect(table.querySelector('thead')!.className).toMatch(/\bsticky\b.*\btop-0\b/)
  // On a phone the table scrolls sideways in its box rather than breaking folder names letter by letter.
  expect(table.className).toContain('min-w-[560px]')
  // Beside the file detail on a wide screen the four columns fit without that minimum (checked at 1280px in e2e).
  expect(table.className).toContain('lg:min-w-0')
  const names = table.querySelectorAll('button[aria-label^="Folder "] span.font-mono')
  expect(names.length).toBeGreaterThan(0)
  for (const name of Array.from(names)) {
    expect(name.className).toContain('whitespace-nowrap')
    expect(name.className).not.toContain('overflow-wrap:anywhere')
  }
  const list = within(screen.getByRole('region', { name: 'Problems' })).getByRole('list')
  expect(list.className).toContain('max-h-[min(50svh,520px)]')
  expect(list.className).toContain('overflow-y-auto')
})

test('folders created in the app show who created them', async () => {
  const data = fixtures()
  data.map.folders.push({ folder: 'Projects', read_from: 'Projects', read_grants: ['user:meera', 'user:rohan'], readers: ['meera', 'rohan'], add_from: 'Projects', add_grants: ['user:meera'], adders: ['meera'], created_by: 'meera' })
  start('/admin', admin, data)
  const table = within(await screen.findByRole('table', { name: 'Folders' }))
  expect(table.getByText('Created by meera')).toBeTruthy()
  expect(table.getAllByText(/^Created by/)).toHaveLength(1)
  fireEvent.click(table.getByRole('button', { name: 'Folder Projects' }))
  expect(table.getByRole('button', { name: 'Edit access' })).toBeTruthy()
})
