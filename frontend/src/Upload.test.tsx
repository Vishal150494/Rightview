import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'
import type { components } from './api/schema'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

async function openUploadForm() {
  const [button] = await screen.findAllByRole('button', { name: 'Upload PDFs' }, { timeout: 5000 })
  fireEvent.click(button)
}

async function chooseFileAction(name: string, action: string) {
  const trigger = await screen.findByRole('button', { name: 'Actions for ' + name })
  trigger.focus()
  fireEvent.click(trigger)
  fireEvent.click(await screen.findByRole('menuitem', { name: action }))
  return trigger
}

test('shows the audience before uploading', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({ file_count: 0, total_files: 0 })])
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  await openUploadForm()
  const picker = await screen.findByLabelText('Choose files')
  fireEvent.change(picker, { target: { files: [new File(['pdf'], 'a.pdf', { type: 'application/pdf' })] } })
  expect(await screen.findByText('Who will see files in HR: meera')).toBeTruthy()
})

test('a folder the server will not describe says you cannot add there', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ detail: 'Adding files to this folder is not allowed' }, { status: 403 })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  await openUploadForm()
  const picker = await screen.findByLabelText('Choose files')
  fireEvent.change(picker, { target: { files: [new File(['pdf'], 'a.pdf', { type: 'application/pdf' })] } })
  expect((await screen.findAllByText("You can't add files to HR")).length).toBeGreaterThan(0)
  expect(screen.queryByText(/Who will see files in HR/)).toBeNull()
  expect(screen.queryByText('Adding files to this folder is not allowed')).toBeNull()
})

test.each(['Choose files', 'Choose folder'])('%s can queue the same file again after saving', async label => {
  const directory = label === 'Choose folder'
  if (directory) Object.defineProperty(HTMLInputElement.prototype, 'webkitdirectory', { configurable: true, value: false })
  history.replaceState(null, '', '/upload')
  const folder = directory ? 'HR/Batch' : 'HR'
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files' && init.method === 'POST') return Response.json({ file_id: 9, folder, name: 'a.pdf', status: 'ready', reason: null }, { status: 201 })
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(`Unexpected request ${url}`)
  }))
  try {
    render(<App />)
    await openUploadForm()
    const picker = await screen.findByLabelText(label) as HTMLInputElement
    const file = new File(['pdf'], 'a.pdf', { type: 'application/pdf' })
    if (directory) Object.defineProperty(file, 'webkitRelativePath', { value: 'Batch/a.pdf' })
    // jsdom cannot set a nonempty file input value or suppress a repeated pick.
    Object.defineProperty(picker, 'value', { configurable: true, writable: true, value: '' })
    function choose() {
      if (picker.value === file.name) return
      picker.value = file.name
      fireEvent.change(picker, { target: { files: [file] } })
    }

    choose()
    await screen.findByText(`Who will see files in ${folder}: meera`)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('1 ready, 0 unreadable, 0 not uploaded')

    choose()
    await screen.findByText('Waiting')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' }).hasAttribute('disabled')).toBe(false))
    expect(screen.queryByText('1 ready, 0 unreadable, 0 not uploaded')).toBeNull()
  } finally {
    if (directory) delete (HTMLInputElement.prototype as Partial<HTMLInputElement>).webkitdirectory
  }
})


test('shows recovery instructions and asks before deleting', async () => {
  history.replaceState(null, '', '/upload')
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([{ file_id: 9, folder: 'HR', name: 'slip.pdf', status: 'missing', reason: null, has_override: true }])
    if (url === '/api/files/9' && init.method === 'DELETE') return Response.json({ status: 'ok' })
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  expect(await screen.findByText(/Missing from the store. Replace it to restore it/)).toBeTruthy()
  expect(screen.getByText('Access set by admin')).toBeTruthy()
  await chooseFileAction('slip.pdf', 'Delete')
  expect(screen.getByText('Delete slip.pdf?')).toBeTruthy()
  expect(request.mock.calls.some(([url]) => url === '/api/files/9')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  await screen.findByRole('heading', { name: 'Files in HR' })
})

test('requires confirmation and uploads one file at a time', async () => {
  history.replaceState(null, '', '/upload')
  let finish!: (value: Response) => void
  const requests: FormData[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'Policies', everyone: true, readers: ['meera'] }])
    if (url === '/api/files' && init.method === 'GET') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: true, readers: ['meera'], rule_folder: 'Policies', override: false })
    if (url === '/api/files' && init.method === 'POST') {
      requests.push(init.body as FormData)
      if (requests.length === 1) return new Promise<Response>(resolve => { finish = resolve })
      return Response.json({ file_id: 2, folder: 'Policies', name: 'b.pdf', status: 'unreadable', reason: 'not a readable PDF' }, { status: 201 })
    }
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  await openUploadForm()
  fireEvent.change(await screen.findByLabelText('Choose files'), { target: { files: [new File(['a'], 'a.pdf'), new File(['b'], 'b.pdf')] } })
  const confirm = await screen.findByLabelText('I understand everyone in the company can read files in Policies')
  expect(screen.getByRole('button', { name: 'Save' }).hasAttribute('disabled')).toBe(true)
  fireEvent.click(confirm)
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(requests).toHaveLength(1))
  expect(requests[0].get('confirm_everyone')).toBe('true')
  expect((requests[0].get('file') as File).name).toBe('a.pdf')
  finish(Response.json({ file_id: 1, folder: 'Policies', name: 'a.pdf', status: 'ready', reason: null }, { status: 201 }))
  await screen.findByText(/Saved but unreadable: not a readable PDF/)
  expect(requests).toHaveLength(2)
  expect((requests[1].get('file') as File).name).toBe('b.pdf')
  expect(await screen.findByText('1 ready, 1 unreadable, 0 not uploaded')).toBeTruthy()
})

test('shows the override audience before moving and excludes the current folder', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }, { folder: 'Policies', everyone: true, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([{ file_id: 9, folder: 'HR', name: 'slip.pdf', status: 'changed', reason: null, has_override: true }])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: null, override: true })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  expect(await screen.findByText(/Changed outside Rightview. Replace it to restore it/)).toBeTruthy()
  await chooseFileAction('slip.pdf', 'Move')
  expect(await screen.findByText('Access is set by admin for this file. It stays: meera')).toBeTruthy()
  const dialog = screen.getByRole('dialog')
  expect(Array.from(dialog.querySelectorAll('option')).map(x => x.value)).toEqual(['Policies'])
})

test('keeps folder structure and reports non-PDF files', async () => {
  const set = vi.spyOn(FormData.prototype, 'set')
  Object.defineProperty(HTMLInputElement.prototype, 'webkitdirectory', { configurable: true, value: false })
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files' && init.method === 'POST') return Response.json({ file_id: 9, folder: 'HR/Reviews2026/sub', name: 'b.pdf', status: 'ready', reason: null }, { status: 201 })
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  const pdf = new File(['a'], 'b.pdf'); Object.defineProperty(pdf, 'webkitRelativePath', { value: 'Reviews2026/sub/b.pdf' })
  const text = new File(['b'], 'b.txt'); Object.defineProperty(text, 'webkitRelativePath', { value: 'Reviews/b.txt' })
  await openUploadForm()
  fireEvent.change(await screen.findByLabelText('Choose folder'), { target: { files: [pdf, text] } })
  expect(await screen.findByText('Who will see files in HR/Reviews2026/sub: meera')).toBeTruthy()
  expect(screen.getByText('b.txt').closest('li')?.textContent).toContain('Not a PDF, not uploaded')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(set).toHaveBeenCalledWith('file', pdf, 'b.pdf'))
  set.mockRestore()
  delete (HTMLInputElement.prototype as Partial<HTMLInputElement>).webkitdirectory
})

test('offers replace when the server reports an existing file', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files' && init.method === 'GET') return Response.json([{ file_id: 9, folder: 'HR', name: 'a.pdf', status: 'ready', reason: null, has_override: false }])
    if (url === '/api/files' && init.method === 'POST') return Response.json({ code: 'exists', detail: 'A file with that name already exists. Use Replace.' }, { status: 409 })
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  await openUploadForm()
  fireEvent.change(await screen.findByLabelText('Choose files'), { target: { files: [new File(['a'], 'a.pdf')] } })
  await screen.findByText('Who will see files in HR: meera')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  const message = await screen.findByText(/A file with this name already exists in HR/)
  expect(message.querySelector('button')?.textContent).toBe('Replace')
})

test('sends everyone confirmation only for files going to everyone-readable folders', async () => {
  Object.defineProperty(HTMLInputElement.prototype, 'webkitdirectory', { configurable: true, value: false })
  history.replaceState(null, '', '/upload')
  const sent: FormData[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files' && init.method === 'GET') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) {
      const folder = new URL(url, location.origin).searchParams.get('folder')!
      const everyone = folder.endsWith('/Policies')
      return Response.json({ can_add: true, everyone, readers: ['meera'], rule_folder: folder, override: false })
    }
    if (url === '/api/files' && init.method === 'POST') {
      sent.push(init.body as FormData)
      return Response.json({ file_id: sent.length, folder: sent.at(-1)!.get('folder'), name: 'a.pdf', status: 'ready', reason: null }, { status: 201 })
    }
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  const first = new File(['a'], 'a.pdf'); Object.defineProperty(first, 'webkitRelativePath', { value: 'Batch/Private/a.pdf' })
  const second = new File(['b'], 'b.pdf'); Object.defineProperty(second, 'webkitRelativePath', { value: 'Batch/Policies/b.pdf' })
  await openUploadForm()
  fireEvent.change(await screen.findByLabelText('Choose folder'), { target: { files: [first, second] } })
  fireEvent.click(await screen.findByLabelText('I understand everyone in the company can read files in HR/Batch/Policies'))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[0].get('confirm_everyone')).toBeNull()
  expect(sent[1].get('confirm_everyone')).toBe('true')
  delete (HTMLInputElement.prototype as Partial<HTMLInputElement>).webkitdirectory
})


test.each([
  ['replacement.pdf', 'New name: replacement.pdf', 'ready'],
  ['slip.pdf', 'Name stays: slip.pdf', 'ready'],
  ['taken.pdf', 'New name: taken.pdf', 'conflict'],
  ['scan.pdf', 'New name: scan.pdf', 'unreadable'],
] as const)('previews and submits a replacement named %s', async (name, preview, status) => {
  const set = vi.spyOn(FormData.prototype, 'set')
  history.replaceState(null, '', '/upload')
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([{ file_id: 9, folder: 'HR', name: 'slip.pdf', status: 'ready', reason: null, has_override: false }])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    if (url === '/api/files/9/replace' && init.method === 'POST') return status === 'conflict'
      ? Response.json({ code: 'exists', detail: 'A file with that name already exists in this folder.' }, { status: 409 })
      : Response.json({ file_id: 9, folder: 'HR', name, status, reason: status === 'unreadable' ? 'Empty PDF' : null })
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  await chooseFileAction('slip.pdf', 'Replace')
  const dialog = within(screen.getByRole('dialog', { name: 'replace slip.pdf' }))
  const replacement = new File(['pdf'], name)
  fireEvent.change(dialog.getByLabelText('Replacement PDF'), { target: { files: [replacement] } })
  try {
    await dialog.findByText('Who can see it: meera')
    expect(dialog.getByText(preview)).toBeTruthy()
    fireEvent.click(dialog.getByRole('button', { name: 'Confirm replace' }))
    if (status === 'conflict') {
      expect((await dialog.findByRole('alert')).textContent).toBe('A file with that name already exists in this folder.')
    } else if (status === 'unreadable') {
      expect((await dialog.findByRole('alert')).textContent).toBe(
        "Saved but unreadable: Empty PDF. Replace it with a readable PDF (scanned PDFs aren't supported yet)",
      )
      expect(screen.getByRole('dialog', { name: 'replace slip.pdf' })).toBeTruthy()
    } else {
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    }
    if (status !== 'conflict') {
      await waitFor(() => expect(request.mock.calls.filter(([url]) => url === '/api/files')).toHaveLength(2))
    }
    expect(set).toHaveBeenCalledWith('file', replacement, name)
  } finally {
    set.mockRestore()
  }
})


function startFileActions(failDelete = false) {
  history.replaceState(null, '', '/upload')
  let rows = [
    { file_id: 1, folder: 'HR', name: 'first.pdf', status: 'ready', reason: null, has_override: false },
    { file_id: 2, folder: 'HR', name: 'second.pdf', status: 'ready', reason: null, has_override: false },
    { file_id: 3, folder: 'HR', name: 'third.pdf', status: 'ready', reason: null, has_override: false },
  ]
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json(rows)
    if (url === '/api/files/2' && init.method === 'DELETE') {
      if (failDelete) return Response.json({ detail: 'File not found' }, { status: 404 })
      rows = rows.filter(row => row.file_id !== 2)
      return Response.json({ status: 'ok' })
    }
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  return request
}

async function openSecondDelete() {
  return chooseFileAction('second.pdf', 'Delete')
}

test('focuses the second file dialog and deletes the selected file', async () => {
  const request = startFileActions()
  await openSecondDelete()
  const dialog = await screen.findByRole('dialog', { name: 'delete second.pdf' })
  expect(within(dialog).getByText('Delete second.pdf?')).toBeTruthy()
  await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true))
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm delete' }))
  await waitFor(() => expect(screen.queryByText('second.pdf')).toBeNull())
  expect(request.mock.calls.some(([url, init]) => url === '/api/files/2' && init.method === 'DELETE')).toBe(true)
})

test.each(['Cancel', 'Escape'])('%s closes without deleting and restores focus', async method => {
  const request = startFileActions()
  const button = await openSecondDelete()
  const dialog = await screen.findByRole('dialog', { name: 'delete second.pdf' })
  if (method === 'Cancel') fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  else fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(document.activeElement).toBe(button))
  expect(request.mock.calls.some(([, init]) => init.method === 'DELETE')).toBe(false)
})

test('shows delete errors inside the dialog', async () => {
  startFileActions(true)
  await openSecondDelete()
  const dialog = await screen.findByRole('dialog', { name: 'delete second.pdf' })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm delete' }))
  expect(await within(dialog).findByText('File not found')).toBeTruthy()
})

type Folder = components['schemas']['UploadFolder']
type Entry = components['schemas']['FileEntry']

function folder(overrides: Partial<Folder>): Folder {
  return { folder: 'HR', readers: ['meera'], readers_vary: false, everyone: false, personal_owner: null, file_count: 1, total_files: 1, last_added_at: '2026-12-02T00:00:00Z', created: false, can_edit_access: false, can_delete: false, ...overrides }
}

function startBrowse(folders: Folder[], files: Entry[] = []) {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json(folders)
    if (url === '/api/files') return Response.json(files)
    throw new Error('Unexpected request ' + url)
  }))
  render(<App />)
}

test('shows reader variation on the folder card and explains it in the open folder', async () => {
  startBrowse([folder({ readers_vary: true }), folder({ folder: 'Policies', everyone: true })])
  const cards = within(await screen.findByRole('list', { name: 'Recent folders' }))
  const hr = cards.getByRole('button', { name: /HR/ })
  expect(within(hr).getByText('Varies inside')).toBeTruthy()
  fireEvent.click(hr)
  expect(screen.getByText('Files placed directly here can be read by meera')).toBeTruthy()
  expect(screen.getByText('Some files or subfolders inside have other readers.')).toBeTruthy()
  const policies = cards.getByRole('button', { name: /Policies/ })
  expect(within(policies).queryByText('Varies inside')).toBeNull()
  fireEvent.click(policies)
  expect(screen.getByText('Files placed directly here can be read by Everyone in the company')).toBeTruthy()
  expect(screen.queryByText('Some files or subfolders inside have other readers.')).toBeNull()
})

test('orders recent folders by latest addition, then path with undated folders last', async () => {
  startBrowse([
    folder({ folder: 'Z' }),
    folder({ folder: 'Archive', file_count: 0, total_files: 0, last_added_at: null }),
    folder({ folder: 'HR/Latest', last_added_at: '2026-12-03T00:00:00.000001+00:00' }),
    folder({ folder: 'Older', last_added_at: '2026-12-03T00:00:00+00:00' }),
    folder({ folder: 'HR' }),
  ])
  const cards = within(await screen.findByRole('list', { name: 'Recent folders' })).getAllByRole('button')
  expect(cards.map(card => card.textContent)).toEqual([
    'HR · Latest1 file · 3 Decmeera',
    'Older1 file · 3 Decmeera',
    'HR1 file · 2 Decmeera',
    'Z1 file · 2 Decmeera',
    'ArchiveEmptymeera',
  ])
  expect(cards[0].getAttribute('aria-pressed')).toBe('true')
  const breadcrumb = within(screen.getByRole('navigation', { name: 'Breadcrumb' }))
  fireEvent.click(breadcrumb.getByRole('link', { name: 'HR' }))
  expect(screen.getByRole('heading', { name: 'Files in HR' })).toBeTruthy()
  const tree = within(screen.getByRole('tree', { name: 'Folders you can add to' }))
  const child = tree.getByRole('treeitem', { name: 'HR/Latest' })
  fireEvent.click(within(child).getByText('Latest'))
  expect(child.getAttribute('aria-selected')).toBe('true')
  expect(screen.getByRole('heading', { name: 'Files in HR/Latest' })).toBeTruthy()
})

test.each([
  [folder({ folder: 'Policies/Travel', file_count: 0, total_files: 0, last_added_at: null, created: true, everyone: true }), 'slate', 'Policies · Travel', 'Everyone', 'Empty · new'],
  [folder({ folder: 'Policies', everyone: true, personal_owner: 'rohan' }), 'amber', 'Policies', 'Everyone', '1 file · 2 Dec'],
  [folder({ folder: 'HR/Payslips/Rohan', personal_owner: 'rohan', readers: ['meera', 'rohan', 'a', 'b'] }), 'navy', 'Payslips · Rohan', 'meera, rohan +2', '1 file · 2 Dec'],
  [folder({ folder: 'HR', file_count: 2, total_files: 2 }), 'teal', 'HR', 'meera', '2 files · 2 Dec'],
  [folder({ folder: 'HR/Payslips', file_count: 0, total_files: 4 }), 'teal', 'HR · Payslips', 'meera', '4 files · 2 Dec'],
] as const)('shows the %s folder card', async (entry, colour, title, readers, meta) => {
  startBrowse([entry])
  const card = within(within(await screen.findByRole('list', { name: 'Recent folders' })).getByRole('button'))
  expect(card.getByText(title)).toBeTruthy()
  expect(card.getByText(readers)).toBeTruthy()
  expect(card.getByText(meta)).toBeTruthy()
  expect(card.getByAltText('').getAttribute('src')).toMatch('folder-3d-' + colour + '.svg')
})

test('disables the scroll arrows at the ends', async () => {
  startBrowse([folder({}), folder({ folder: 'Second' })])
  const rail = await screen.findByRole('list', { name: 'Recent folders' })
  Object.defineProperties(rail, { clientWidth: { value: 210 }, scrollWidth: { value: 420 } })
  const left = screen.getByRole('button', { name: 'Scroll folders left' }) as HTMLButtonElement
  const right = screen.getByRole('button', { name: 'Scroll folders right' }) as HTMLButtonElement
  fireEvent.scroll(rail)
  expect(left.disabled).toBe(true)
  expect(right.disabled).toBe(false)
  rail.scrollLeft = 210
  fireEvent.scroll(rail)
  expect(left.disabled).toBe(false)
  expect(right.disabled).toBe(true)
})

test('toggles the file view and formats file details including missing values', async () => {
  const first: Entry = { file_id: 1, folder: 'HR', name: 'first.pdf', size_bytes: 217088, added_at: '2026-12-02T00:00:00Z', added_by: 'meera', has_override: false, status: 'ready', reason: null }
  startBrowse([folder({})], [
    first,
    { ...first, file_id: 2, name: 'second.pdf', size_bytes: 1468006 },
    { ...first, file_id: 3, name: 'third.pdf', size_bytes: null, added_at: null, added_by: null, status: 'unreadable', reason: 'Empty PDF' },
  ])
  const list = await screen.findByRole('button', { name: 'List view' })
  const row = within(await screen.findByRole('row', { name: /first.pdf/ }))
  expect(list.getAttribute('aria-pressed')).toBe('true')
  expect(row.getByText('212 KB')).toBeTruthy()
  expect(row.getByText('2 Dec 2026')).toBeTruthy()
  expect(row.getByText('meera')).toBeTruthy()
  expect(screen.getByText('1.4 MB')).toBeTruthy()
  const unreadable = within(screen.getByRole('row', { name: /third.pdf/ }))
  expect(unreadable.getAllByText('—')).toHaveLength(3)
  expect(unreadable.getByText('Unreadable')).toBeTruthy()
  expect(unreadable.getByText('Empty PDF')).toBeTruthy()
  const grid = screen.getByRole('button', { name: 'Grid view' })
  fireEvent.click(grid)
  expect(grid.getAttribute('aria-pressed')).toBe('true')
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.getByText('212 KB · 2 Dec 2026 · meera')).toBeTruthy()
  fireEvent.click(list)
  expect(screen.getByRole('table')).toBeTruthy()
})

test('shows an empty folder and opens the existing upload form from it', async () => {
  startBrowse([folder({}), folder({ folder: 'HR/Empty', readers: ['meera', 'rohan'], file_count: 0, total_files: 0, last_added_at: null })])
  fireEvent.click(await screen.findByRole('button', { name: /^HR · Empty/ }))
  const heading = screen.getByRole('heading', { name: 'No files in HR/Empty yet' })
  const empty = within(heading.parentElement!)
  expect(empty.getByAltText('').getAttribute('src')).toMatch('folder-3d-slate.svg')
  expect(empty.getByText('meera, rohan can read what you add here.')).toBeTruthy()
  fireEvent.click(empty.getByRole('button', { name: 'Upload PDFs' }))
  expect((screen.getByLabelText('Target folder') as HTMLSelectElement).value).toBe('HR/Empty')
  fireEvent.click(screen.getByRole('button', { name: 'Back to files' }))
  expect(screen.getByRole('heading', { name: 'No files in HR/Empty yet' })).toBeTruthy()
})


test('a folder with files only in its subfolders points to them instead of looking empty', async () => {
  const slip: Entry = { file_id: 4, folder: 'HR/Payslips/Rohan', name: 'slip.pdf', size_bytes: 1024, added_at: '2026-12-02T00:00:00Z', added_by: 'meera', has_override: false, status: 'ready', reason: null }
  startBrowse([
    folder({}),
    folder({ folder: 'HR/Payslips', file_count: 0, total_files: 3 }),
    folder({ folder: 'HR/Payslips/Ananya', file_count: 2, total_files: 2 }),
    folder({ folder: 'HR/Payslips/Rohan', file_count: 1, total_files: 1, personal_owner: 'Rohan' }),
    folder({ folder: 'HR/Payslips/Old', file_count: 0, total_files: 0, last_added_at: null }),
  ], [slip, { ...slip, file_id: 5, folder: 'HR/Payslips/Ananya' }, { ...slip, file_id: 6, folder: 'HR/Payslips/Ananya', name: 'two.pdf' }])
  fireEvent.click(await screen.findByRole('button', { name: /^HR · Payslips3 files/ }))
  expect(screen.getByText(/No files directly in/).textContent).toBe('No files directly in HR/Payslips. 3 files in its subfolders.')
  expect(screen.queryByRole('heading', { name: /No files in HR\/Payslips/ })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Open HR/Payslips/Old' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Open HR/Payslips/Ananya' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Open HR/Payslips/Rohan' }))
  expect(await screen.findByRole('heading', { name: 'Files in HR/Payslips/Rohan' })).toBeTruthy()
  expect(screen.getByRole('row', { name: /slip.pdf/ })).toBeTruthy()
})

test('search replaces browse content, shows view-only results and clears', async () => {
  history.replaceState(null, '', '/upload')
  const request = vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({})])
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/files/search?')) return Response.json(url.includes('nothing') ? [] : [
      { file_id: 1, folder: 'Finance', name: 'report.pdf', status: 'ready', reason: null, has_override: false, size_bytes: null, added_at: null, added_by: null, view_only: true },
    ])
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  const input = await screen.findByLabelText('Search files')
  fireEvent.change(input, { target: { value: 'r' } })
  await new Promise(resolve => setTimeout(resolve, 300))
  expect(request.mock.calls.some(([url]) => url.startsWith('/api/files/search?'))).toBe(false)
  fireEvent.change(input, { target: { value: 'report' } })
  expect(request.mock.calls.some(([url]) => url.startsWith('/api/files/search?'))).toBe(false)
  await new Promise(resolve => setTimeout(resolve, 150))
  expect(request.mock.calls.some(([url]) => url.startsWith('/api/files/search?'))).toBe(false)
  expect(await screen.findByText('report.pdf')).toBeTruthy()
  expect(screen.getByText('View only')).toBeTruthy()
  expect(screen.getByText(/Replacing, moving or deleting requires read access to the file/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Actions for report.pdf' })).toBeNull()
  expect(screen.queryByRole('list', { name: 'Recent folders' })).toBeNull()
  expect(screen.getByText('Finance · 1')).toBeTruthy()
  fireEvent.change(input, { target: { value: 'nothing' } })
  expect(await screen.findByText('No matches')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Clear search' }))
  expect(screen.getByRole('list', { name: 'Recent folders' })).toBeTruthy()
})

test.each([false, true])('creates a folder or shows a conflict (%s)', async conflict => {
  history.replaceState(null, '', '/upload')
  let folders = [folder({})]
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json(folders)
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false, usernames: ['meera', 'rohan'] })
    if (url === '/api/folders' && init.method === 'POST') {
      if (conflict) return Response.json({ detail: 'Folder already exists' }, { status: 409 })
      folders = [...folders, folder({ folder: 'HR/New', file_count: 0, total_files: 0, last_added_at: null, created: true })]
      return Response.json(folders[1], { status: 201 })
    }
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'New folder' }))
  fireEvent.change(screen.getByLabelText('Folder name'), { target: { value: 'New' } })
  expect(await screen.findByText('Who can read it: meera, rohan')).toBeTruthy()
  expect(screen.queryByText(/same as|ask your admin/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Create folder' }))
  if (conflict) expect(await screen.findByText('Folder already exists')).toBeTruthy()
  else expect(await screen.findByRole('heading', { name: 'Files in HR/New' })).toBeTruthy()
  const call = request.mock.calls.find(([url]) => url === '/api/folders')
  expect(JSON.parse(call![1].body as string)).toEqual({ folder: 'HR/New' })
})


test('drops files into the selected folder like the file picker', async () => {
  history.replaceState(null, '', '/upload')
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({}), folder({ folder: 'HR/Team', file_count: 0, total_files: 0, last_added_at: null })])
    if (url === '/api/files' && init.method === 'POST') return Response.json({ file_id: 1, folder: 'HR/Team', name: 'drop.pdf', status: 'ready', reason: null }, { status: 201 })
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  const tree = within(await screen.findByRole('tree', { name: 'Folders you can add to' }))
  fireEvent.click(tree.getByRole('button', { name: 'Expand HR' }))
  fireEvent.keyDown(tree.getByRole('treeitem', { name: 'HR/Team' }), { key: 'Enter' })
  await openUploadForm()
  expect((screen.getByLabelText('Target folder') as HTMLSelectElement).value).toBe('HR/Team')
  expect(screen.queryByLabelText('New subfolder')).toBeNull()
  const file = new File(['pdf'], 'drop.pdf', { type: 'application/pdf' })
  fireEvent.drop(screen.getByText('Drop one or more PDFs here').parentElement!, { dataTransfer: { files: [file] } })
  expect(await screen.findByText('Who will see files in HR/Team: meera')).toBeTruthy()
  expect(screen.getByText('drop.pdf')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('1 ready, 0 unreadable, 0 not uploaded')
  const call = request.mock.calls.find(([url, init]) => url === '/api/files' && init.method === 'POST')
  expect((call![1].body as FormData).get('folder')).toBe('HR/Team')
  expect(((call![1].body as FormData).get('file') as File).name).toBe(file.name)
})


test.each(['/api/upload/folders', '/api/files'])('shows loading skeletons while %s loads', async pending => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === pending) return new Promise<Response>(() => {})
    if (url === '/api/upload/folders') return Response.json([folder({})])
    if (url === '/api/files') return Response.json([])
    throw new Error(url)
  }))
  render(<App />)
  const status = await screen.findByRole('status', { name: 'Loading folders' })
  expect(status.querySelectorAll('[data-skeleton]').length).toBeGreaterThanOrEqual(6)
})

test.each(['/api/upload/folders', '/api/files'])('retries a failed %s load', async failed => {
  history.replaceState(null, '', '/upload')
  let attempts = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === failed && attempts++ === 0) return Response.json({ detail: 'Unavailable' }, { status: 503 })
    if (url === '/api/upload/folders') return Response.json([folder({})])
    if (url === '/api/files') return Response.json([])
    throw new Error(url)
  }))
  render(<App />)
  expect(await screen.findByText("Couldn't load your files. Check that Rightview is running, then try again.")).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('heading', { name: 'Files in HR' })).toBeTruthy()
})

const treeFolders = () => [
  folder({ folder: 'HR', file_count: 1, total_files: 7, last_added_at: '2026-12-01T00:00:00Z' }),
  folder({ folder: 'HR/Payslips', file_count: 0, total_files: 4, last_added_at: '2026-12-03T00:00:00Z' }),
  folder({ folder: 'HR/Payslips/Rohan', file_count: 2, total_files: 2, personal_owner: 'Rohan', last_added_at: '2026-12-03T00:00:00Z' }),
  folder({ folder: 'HR/Reviews', file_count: 1, total_files: 1, last_added_at: '2026-11-01T00:00:00Z' }),
  folder({ folder: 'Policies', file_count: 5, total_files: 5, everyone: true, last_added_at: '2026-11-02T00:00:00Z' }),
]

test('the folder tree expands, collapses and moves with the arrow keys', async () => {
  startBrowse(treeFolders())
  const tree = within(await screen.findByRole('tree', { name: 'Folders you can add to' }))
  expect(screen.queryByRole('button', { name: /^All folders/ })).toBeNull()
  // The newest folder (HR/Payslips) is selected, so only its ancestor HR starts expanded.
  const hr = tree.getByRole('treeitem', { name: 'HR' })
  const payslips = tree.getByRole('treeitem', { name: 'HR/Payslips' })
  expect(hr.getAttribute('aria-expanded')).toBe('true')
  expect(hr.getAttribute('aria-level')).toBe('1')
  expect(payslips.getAttribute('aria-level')).toBe('2')
  expect(payslips.getAttribute('aria-selected')).toBe('true')
  expect(payslips.getAttribute('aria-expanded')).toBe('false')
  expect(payslips.getAttribute('tabindex')).toBe('0')
  expect(tree.queryByRole('treeitem', { name: 'HR/Payslips/Rohan' })).toBeNull()
  expect(tree.getByRole('treeitem', { name: 'Policies' }).getAttribute('aria-expanded')).toBeNull()
  expect(within(payslips).getByText('4')).toBeTruthy()
  expect(within(hr).getAllByRole('group')).toHaveLength(1)

  payslips.focus()
  fireEvent.keyDown(payslips, { key: 'ArrowRight' })
  expect(payslips.getAttribute('aria-expanded')).toBe('true')
  expect(tree.getByRole('button', { name: 'Collapse HR/Payslips' }).getAttribute('aria-expanded')).toBe('true')
  fireEvent.keyDown(payslips, { key: 'ArrowRight' })
  const rohan = tree.getByRole('treeitem', { name: 'HR/Payslips/Rohan' })
  expect(document.activeElement).toBe(rohan)
  expect(rohan.getAttribute('aria-level')).toBe('3')
  fireEvent.keyDown(rohan, { key: 'ArrowDown' })
  expect(document.activeElement).toBe(tree.getByRole('treeitem', { name: 'HR/Reviews' }))
  fireEvent.keyDown(document.activeElement!, { key: 'ArrowUp' })
  expect(document.activeElement).toBe(rohan)
  fireEvent.keyDown(rohan, { key: 'ArrowLeft' })
  expect(document.activeElement).toBe(payslips)
  fireEvent.keyDown(payslips, { key: 'ArrowLeft' })
  expect(payslips.getAttribute('aria-expanded')).toBe('false')
  fireEvent.keyDown(payslips, { key: 'ArrowLeft' })
  expect(document.activeElement).toBe(hr)
  fireEvent.keyDown(hr, { key: 'ArrowLeft' })
  expect(hr.getAttribute('aria-expanded')).toBe('false')
  expect(tree.queryByRole('treeitem', { name: 'HR/Payslips' })).toBeNull()
  fireEvent.keyDown(hr, { key: 'ArrowDown' })
  const policies = tree.getByRole('treeitem', { name: 'Policies' })
  expect(document.activeElement).toBe(policies)
  fireEvent.keyDown(policies, { key: ' ' })
  expect(policies.getAttribute('aria-selected')).toBe('true')
  expect(screen.getByRole('heading', { name: 'Files in Policies' })).toBeTruthy()
  fireEvent.click(tree.getByRole('button', { name: 'Expand HR' }))
  expect(hr.getAttribute('aria-expanded')).toBe('true')
  expect(screen.getByRole('heading', { name: 'Files in Policies' })).toBeTruthy()
})

test('a folder picked from the cards opens its branch in the tree', async () => {
  startBrowse(treeFolders())
  const tree = within(await screen.findByRole('tree', { name: 'Folders you can add to' }))
  fireEvent.click(screen.getByRole('button', { name: /^Payslips · Rohan/ }))
  const rohan = tree.getByRole('treeitem', { name: 'HR/Payslips/Rohan' })
  expect(rohan.getAttribute('aria-selected')).toBe('true')
  expect(tree.getByRole('treeitem', { name: 'HR/Payslips' }).getAttribute('aria-expanded')).toBe('true')
})

test('under 1024px the folders sit in a closed card above the recent folders', async () => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 800 })
  try {
    startBrowse(treeFolders())
    const toggle = await screen.findByRole('button', { name: 'Show folders' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('tree')).toBeNull()
    expect(screen.queryByRole('complementary', { name: 'Folders you can add to' })).toBeNull()
    expect(toggle.compareDocumentPosition(screen.getByRole('list', { name: 'Recent folders' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(toggle)
    expect(screen.getByRole('button', { name: 'Hide folders' }).getAttribute('aria-expanded')).toBe('true')
    const tree = within(screen.getByRole('tree', { name: 'Folders you can add to' }))
    fireEvent.click(within(tree.getByRole('treeitem', { name: 'HR/Reviews' })).getByText('Reviews'))
    expect(screen.getByRole('heading', { name: 'Files in HR/Reviews' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Hide folders' }))
    expect(screen.queryByRole('tree')).toBeNull()
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1024 })
  }
})

test('the files list scrolls inside its own box with a sticky header', async () => {
  const file: Entry = { file_id: 1, folder: 'HR', name: 'first.pdf', size_bytes: 1, added_at: null, added_by: null, has_override: false, status: 'ready', reason: null }
  startBrowse([folder({})], [file])
  const table = await screen.findByRole('table')
  expect(table.parentElement!.className).toContain('max-h-[min(60svh,640px)]')
  expect(table.parentElement!.className).toContain('overflow-y-auto')
  expect(table.querySelector('thead')!.className).toMatch(/\bsticky\b.*\btop-0\b/)
  fireEvent.click(screen.getByRole('button', { name: 'Grid view' }))
  expect(screen.getByText('first.pdf').closest('ul')!.parentElement!.className).toContain('max-h-[min(60svh,640px)]')
})

const people = [
  { username: 'ananya', full_name: 'Ananya Rao', can_add: false },
  { username: 'finance_user', full_name: null, can_add: true },
  { username: 'meera', full_name: 'Meera Iyer', can_add: true },
  { username: 'rohan', full_name: 'Rohan Mehta', can_add: false },
]

test('creates a top-level folder with chosen readers and adders', async () => {
  history.replaceState(null, '', '/upload')
  let folders = [folder({})]
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json(folders)
    if (url === '/api/files') return Response.json([])
    if (url === '/api/upload/people') return Response.json(people)
    if (url === '/api/folders' && init.method === 'POST') {
      folders = [...folders, folder({ folder: 'Projects', readers: ['meera', 'rohan'], file_count: 0, total_files: 0, last_added_at: null, created: true, can_edit_access: true })]
      return Response.json(folders[1], { status: 201 })
    }
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'New folder' }))
  const dialog = within(await screen.findByRole('dialog', { name: 'New folder' }))
  fireEvent.change(dialog.getByLabelText('Inside'), { target: { value: '' } })
  expect((dialog.getByRole('option', { name: 'Top level (new main folder)' }) as HTMLOptionElement).selected).toBe(true)
  fireEvent.change(dialog.getByLabelText('Folder name'), { target: { value: 'Projects' } })
  const readers = within(await dialog.findByRole('group', { name: 'Who can read it' }))
  const adders = within(dialog.getByRole('group', { name: 'Who can add files' }))
  const creator = readers.getByRole('checkbox', { name: /meera/ }) as HTMLInputElement
  expect(creator.checked && creator.disabled).toBe(true)
  expect(readers.getByText('· Rohan Mehta')).toBeTruthy()
  expect(adders.getAllByRole('checkbox').map(box => box.parentElement!.textContent)).toEqual(['finance_user', 'meera · Meera Iyer (creator)'])
  fireEvent.click(readers.getByRole('checkbox', { name: 'Everyone in the company' }))
  expect(dialog.getByText('Everyone in the company will be able to read files in this folder.')).toBeTruthy()
  expect((readers.getByRole('checkbox', { name: /rohan/ }) as HTMLInputElement).disabled).toBe(true)
  fireEvent.click(readers.getByRole('checkbox', { name: 'Everyone in the company' }))
  fireEvent.click(readers.getByRole('checkbox', { name: /rohan/ }))
  const financeReads = readers.getByRole('checkbox', { name: /finance_user/ }) as HTMLInputElement
  expect(financeReads.checked || financeReads.disabled).toBe(false)
  fireEvent.click(adders.getByRole('checkbox', { name: /finance_user/ }))
  // Everyone who can add files can also read them (D82): the read box is ticked and locked.
  expect(financeReads.checked && financeReads.disabled).toBe(true)
  expect(financeReads.parentElement!.textContent).toBe('finance_user (can add files)')
  expect(request.mock.calls.some(([url]) => String(url).startsWith('/api/upload/audience'))).toBe(false)
  fireEvent.click(dialog.getByRole('button', { name: 'Create folder' }))
  expect(await screen.findByRole('heading', { name: 'Files in Projects' })).toBeTruthy()
  const call = request.mock.calls.find(([url]) => url === '/api/folders')
  expect(JSON.parse(call![1].body as string)).toEqual({ folder: 'Projects', readers: ['rohan', 'finance_user'], everyone: false, adders: ['finance_user'] })
  expect(screen.getByRole('button', { name: 'Edit access' })).toBeTruthy()
})

test('the creator edits who can read a top-level folder', async () => {
  history.replaceState(null, '', '/upload')
  const request = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({ folder: 'Projects', readers: ['meera', 'rohan'], created: true, can_edit_access: true })])
    if (url === '/api/files') return Response.json([])
    if (url === '/api/upload/people') return Response.json(people)
    if (url === '/api/upload/folder-access?folder=Projects') return Response.json({ folder: 'Projects', created_by: 'meera', readers: ['meera', 'rohan', 'gone'], everyone: false, adders: ['meera'] })
    if (url === '/api/folders/Projects' && init.method === 'PATCH') return Response.json({ folder: 'Projects', created_by: 'meera', readers: ['ananya', 'meera'], everyone: false, adders: ['meera'] })
    throw new Error(url)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Edit access' }))
  const dialog = within(await screen.findByRole('dialog', { name: 'Edit access to Projects' }))
  const readers = within(await dialog.findByRole('group', { name: 'Who can read it' }))
  expect((readers.getByRole('checkbox', { name: /rohan/ }) as HTMLInputElement).checked).toBe(true)
  fireEvent.click(readers.getByRole('checkbox', { name: /rohan/ }))
  fireEvent.click(readers.getByRole('checkbox', { name: /ananya/ }))
  fireEvent.click(dialog.getByRole('button', { name: 'Save access' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  const call = request.mock.calls.find(([url]) => url === '/api/folders/Projects')
  expect(JSON.parse(call![1].body as string)).toEqual({ readers: ['meera', 'ananya'], everyone: false, adders: ['meera'] })
})

test('folders created by someone else have no Edit access button', async () => {
  startBrowse([folder({ folder: 'Projects', created: true, can_edit_access: false })])
  await screen.findByRole('heading', { name: 'Files in Projects' })
  expect(screen.queryByRole('button', { name: 'Edit access' })).toBeNull()
})

test('the tree lists files in their folder so the count adds up, and opens one in the list', async () => {
  startBrowse([
    folder({ folder: 'HR/Payslips', file_count: 1, total_files: 2 }),
    folder({ folder: 'HR/Payslips/Rohan', file_count: 1, total_files: 1 }),
  ], [
    { file_id: 91, folder: 'HR/Payslips', name: 'Summary.pdf', status: 'ready', reason: null, size_bytes: 2048, added_at: null, added_by: null, has_override: false },
    { file_id: 92, folder: 'HR/Payslips/Rohan', name: 'Slip.pdf', status: 'ready', reason: null, size_bytes: 2048, added_at: null, added_by: null, has_override: false },
  ])
  const tree = within(await screen.findByRole('tree', { name: 'Folders you can add to' }))
  fireEvent.click(tree.getByRole('button', { name: 'Expand HR/Payslips' }))
  expect(tree.getByRole('treeitem', { name: 'HR/Payslips/Rohan' })).toBeTruthy()
  fireEvent.keyDown(tree.getByRole('treeitem', { name: 'Summary.pdf' }), { key: 'Enter' })
  expect(tree.getByRole('treeitem', { name: 'Summary.pdf' }).getAttribute('aria-selected')).toBe('true')
  expect((await screen.findByText('Summary.pdf', { selector: '.font-medium' })).closest('[aria-current]')).toBeTruthy()
})

test('delete folder is off while the folder holds something', async () => {
  startBrowse([folder({ folder: 'Projects', created: true, can_delete: true, total_files: 1 })])
  const button = await screen.findByRole('button', { name: 'Delete folder' })
  expect((button as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByText('Empty the folder first to delete it.')).toBeTruthy()
})

test('files added in several goes before saving join one list that can be saved', async () => {
  history.replaceState(null, '', '/upload')
  const posted: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({})])
    if (url === '/api/files' && init.method === 'POST') {
      posted.push(((init.body as FormData).get('file') as File).name)
      return Response.json({ file_id: posted.length, folder: 'HR', name: posted.at(-1), status: 'ready', reason: null }, { status: 201 })
    }
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(url)
  }))
  render(<App />)
  const pdf = (name: string) => new File(['pdf'], name, { type: 'application/pdf' })
  // Dropping on the file view opens the upload form; dropping anywhere on the form adds to the list.
  fireEvent.drop(await screen.findByRole('heading', { name: 'Files in HR' }), { dataTransfer: { files: [pdf('a.pdf'), pdf('b.pdf')] } })
  await screen.findByText('Who will see files in HR: meera')
  fireEvent.click(screen.getByRole('button', { name: 'Back to files' }))
  await openUploadForm()
  fireEvent.drop(screen.getByRole('heading', { name: /Upload to/ }), { dataTransfer: { files: [pdf('c.pdf'), pdf('a.pdf')] } })
  expect(await screen.findByRole('heading', { name: '3 files chosen' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Remove b.pdf from the list' }))
  const save = screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement
  await vi.waitFor(() => expect(save.disabled).toBe(false))
  fireEvent.click(save)
  await screen.findByText('2 ready, 0 unreadable, 0 not uploaded')
  expect(posted).toEqual(['c.pdf', 'a.pdf'])
})

function startDelete(refuse: number[] = []) {
  history.replaceState(null, '', '/upload')
  let left = [1, 2, 3].map(id => ({ file_id: id, folder: 'HR', name: `f${id}.pdf`, status: 'ready', reason: null, size_bytes: 1, added_at: null, added_by: null, has_override: false }))
  const deleted: number[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({ file_count: left.length, total_files: left.length })])
    if (url === '/api/files') return Response.json(left)
    if (init.method === 'DELETE') {
      const id = Number(url.split('/').at(-1))
      if (refuse.includes(id)) return Response.json({ detail: 'File not found' }, { status: 404 })
      deleted.push(id)
      left = left.filter(file => file.file_id !== id)
      return Response.json({ status: 'ok' })
    }
    throw new Error(url)
  }))
  render(<App />)
  return deleted
}

test('select all deletes every file in the folder after one confirmation', async () => {
  const deleted = startDelete()
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all (3)' }))
  expect(screen.getByText('3 selected')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }))
  const dialog = within(await screen.findByRole('dialog', { name: 'Delete 3 files?' }))
  expect(within(dialog.getByRole('list', { name: 'Files to delete' })).getAllByRole('listitem').map(item => item.textContent)).toEqual(['f1.pdf', 'f2.pdf', 'f3.pdf'])
  expect(deleted).toEqual([])
  fireEvent.click(dialog.getByRole('button', { name: 'Delete 3 files' }))
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(deleted).toEqual([1, 2, 3])
  expect(screen.queryByRole('checkbox', { name: /Select all/ })).toBeNull()
})

test('a file that cannot be deleted is named and the others are still deleted', async () => {
  const deleted = startDelete([2])
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select f2.pdf' }))
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select f3.pdf' }))
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Delete 2 files' }))
  expect(await screen.findByText('f2.pdf: File not found')).toBeTruthy()
  expect(screen.getByRole('dialog', { name: '1 file deleted' })).toBeTruthy()
  expect(deleted).toEqual([3])
  expect(screen.getByText('f1.pdf', { selector: '.font-medium' })).toBeTruthy()
})

test('the result is shown even when no file is left, and the view stays in the folder', async () => {
  history.replaceState(null, '', '/upload')
  let left = [{ file_id: 7, folder: 'HR', name: 'gone.pdf', status: 'ready', reason: null, size_bytes: 1, added_at: null, added_by: null, has_override: false }]
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([
      folder({ last_added_at: left.length ? '2026-12-23T00:00:00Z' : null, file_count: left.length, total_files: left.length }),
      folder({ folder: 'Policies', last_added_at: '2026-12-01T00:00:00Z' })])
    if (url === '/api/files') return Response.json(left)
    if (init.method === 'DELETE') { left = []; return Response.json({ detail: 'File not found' }, { status: 404 }) }
    throw new Error(url)
  }))
  render(<App />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all (1)' }))
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }))
  // A file dropped while the dialog is open is ignored.
  await screen.findByRole('dialog')
  fireEvent.drop(document.body, { dataTransfer: { files: [new File(['pdf'], 'x.pdf')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Delete 1 file' }))
  expect(await screen.findByText('gone.pdf: File not found')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  expect(await screen.findByRole('heading', { name: 'Files in HR' })).toBeTruthy()
})

test('Save works after the audience request failed once', async () => {
  history.replaceState(null, '', '/upload')
  let asked = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([folder({})])
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return ++asked === 1 ? Response.json({ detail: 'Catalog unavailable' }, { status: 503 })
      : Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(url)
  }))
  render(<App />)
  await screen.findByRole('heading', { name: 'Files in HR' })
  fireEvent.drop(document.body, { dataTransfer: { files: [new File(['pdf'], 'x.pdf')] } })
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }))
  await vi.waitFor(() => expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(false))
})

test('an upload that finishes in the background does not change the open folder', async () => {
  history.replaceState(null, '', '/upload')
  let finish = () => {}
  let refreshed = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') { refreshed += 1; return Response.json([folder({}), folder({ folder: 'Projects' })]) }
    if (url === '/api/files' && init.method === 'POST') {
      await new Promise<void>(resolve => { finish = resolve })
      return Response.json({ file_id: 1, folder: 'HR', name: 'a.pdf', status: 'ready', reason: null }, { status: 201 })
    }
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(url)
  }))
  render(<App />)
  await screen.findByRole('heading', { name: 'Files in HR' })
  fireEvent.drop(document.body, { dataTransfer: { files: [new File(['pdf'], 'a.pdf')] } })
  const save = await screen.findByRole('button', { name: 'Save' }) as HTMLButtonElement
  await vi.waitFor(() => expect(save.disabled).toBe(false))
  fireEvent.click(save)
  fireEvent.click(screen.getByRole('button', { name: 'Back to files' }))
  fireEvent.keyDown(await screen.findByRole('treeitem', { name: 'Projects' }), { key: 'Enter' })
  const before = refreshed
  finish()
  await vi.waitFor(() => expect(refreshed).toBeGreaterThan(before))
  await new Promise(resolve => setTimeout(resolve, 50))
  expect(screen.getByRole('heading', { name: 'Files in Projects' })).toBeTruthy()
})
