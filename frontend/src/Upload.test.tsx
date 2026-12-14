import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

test('shows the audience before uploading', async () => {
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  const picker = await screen.findByLabelText('Choose files')
  fireEvent.change(picker, { target: { files: [new File(['pdf'], 'a.pdf', { type: 'application/pdf' })] } })
  expect(await screen.findByText('Who will see files in HR: meera')).toBeTruthy()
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
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(screen.getByText('Delete slip.pdf?')).toBeTruthy()
  expect(request.mock.calls.some(([url]) => url === '/api/files/9')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Confirm delete' }))
  await screen.findByText('My files')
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
  fireEvent.click(screen.getByRole('button', { name: 'Move' }))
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
  fireEvent.change(await screen.findByLabelText('Choose folder'), { target: { files: [first, second] } })
  fireEvent.click(await screen.findByLabelText('I understand everyone in the company can read files in HR/Batch/Policies'))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[0].get('confirm_everyone')).toBeNull()
  expect(sent[1].get('confirm_everyone')).toBe('true')
  delete (HTMLInputElement.prototype as Partial<HTMLInputElement>).webkitdirectory
})


test.each([
  ['replacement.pdf', 'New name: replacement.pdf', false],
  ['slip.pdf', 'Name stays: slip.pdf', false],
  ['taken.pdf', 'New name: taken.pdf', true],
] as const)('previews and submits a replacement named %s', async (name, preview, conflict) => {
  const set = vi.spyOn(FormData.prototype, 'set')
  history.replaceState(null, '', '/upload')
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/me') return Response.json({ username: 'meera', roles: ['HR'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([{ folder: 'HR', everyone: false, readers: ['meera'] }])
    if (url === '/api/files') return Response.json([{ file_id: 9, folder: 'HR', name: 'slip.pdf', status: 'ready', reason: null, has_override: false }])
    if (url.startsWith('/api/upload/audience?')) return Response.json({ can_add: true, everyone: false, readers: ['meera'], rule_folder: 'HR', override: false })
    if (url === '/api/files/9/replace' && init.method === 'POST') return conflict
      ? Response.json({ code: 'exists', detail: 'A file with that name already exists in this folder.' }, { status: 409 })
      : Response.json({ file_id: 9, folder: 'HR', name, status: 'ready', reason: null })
    throw new Error(`Unexpected request ${url}`)
  }))
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Replace' }))
  const dialog = within(screen.getByRole('dialog', { name: 'replace slip.pdf' }))
  const replacement = new File(['pdf'], name)
  fireEvent.change(dialog.getByLabelText('Replacement PDF'), { target: { files: [replacement] } })
  try {
    await dialog.findByText('Who can see it: meera')
    expect(dialog.getByText(preview)).toBeTruthy()
    fireEvent.click(dialog.getByRole('button', { name: 'Confirm replace' }))
    if (conflict) {
      expect((await dialog.findByRole('alert')).textContent).toBe('A file with that name already exists in this folder.')
    } else {
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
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
  await screen.findByText('second.pdf')
  const button = screen.getAllByRole('button', { name: 'Delete' })[1]
  button.focus()
  fireEvent.click(button)
  return button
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
