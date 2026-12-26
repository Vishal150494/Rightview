import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import App from './App'
import { AccessMapPicture } from './AccessMap'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const folder = (name: string, files: number, readers: string[] | null = null) => ({ folder: name, files, readers, subfolders: [] })

function labels(svg: Element) {
  return Array.from(svg.querySelectorAll('text[data-label]')).map(text => text.textContent)
}

test('draws one labelled block per readable folder and four unlabelled decorative blocks', () => {
  render(<AccessMapPicture folders={[folder('HR', 2), folder('Policies', 5)]} />)
  const map = screen.getByRole('img', { name: 'Folders with files you can read: HR, Policies' })
  expect(labels(map)).toEqual(['HR', 'Policies'])
  expect(map.querySelectorAll('[data-block="lit"]')).toHaveLength(2)
  const locked = map.querySelectorAll('[data-block="locked"]')
  expect(locked).toHaveLength(4)
  for (const block of Array.from(locked)) expect(block.querySelector('text, title')).toBeNull()
  expect(Array.from(map.querySelectorAll('[data-block="lit"] text')).map(text => text.textContent)).toEqual(['2', '5'])
  const hidden = screen.getByRole('list')
  expect(hidden.closest('.sr-only')).toBeTruthy()
  expect(within(hidden).getAllByRole('listitem').map(item => item.textContent)).toEqual(['HR: 2 files', 'Policies: 5 files'])
})

test('the decorative blocks do not depend on the data', () => {
  const { unmount } = render(<AccessMapPicture folders={[]} />)
  const empty = screen.getByRole('img', { name: 'Folders with files you can read: none' })
  const shapes = Array.from(empty.querySelectorAll('[data-block="locked"] polygon')).map(p => p.getAttribute('points'))
  unmount()
  render(<AccessMapPicture folders={Array.from({ length: 12 }, (_, n) => folder(`F${n}`, n))} />)
  const full = screen.getByRole('img')
  expect(Array.from(full.querySelectorAll('[data-block="locked"] polygon')).map(p => p.getAttribute('points'))).toEqual(shapes)
})

test('more than eight folders show seven and a +N more block; long names are shortened', () => {
  const folders = [folder('Engineering Handbooks', 3), ...Array.from({ length: 9 }, (_, n) => folder(`Team ${n}`, 1))]
  render(<AccessMapPicture folders={folders} />)
  const map = screen.getByRole('img')
  expect(map.getAttribute('aria-label')).toBe(`Folders with files you can read: ${folders.map(f => f.folder).join(', ')}`)
  expect(labels(map)).toEqual(['Engineerin…', 'Team 0', 'Team 1', 'Team 2', 'Team 3', 'Team 4', 'Team 5', '+3 more'])
  expect(map.querySelectorAll('[data-block="lit"]')).toHaveLength(8)
  expect(map.querySelector('[data-block="lit"] title')!.textContent).toBe('Engineering Handbooks: 3 files')
  expect(within(screen.getByRole('list')).getAllByRole('listitem')).toHaveLength(10)
})

test('labels are at least 11px when the map is 320px wide', () => {
  render(<AccessMapPicture folders={[folder('HR', 1)]} />)
  const map = screen.getByRole('img')
  const [, , width] = map.getAttribute('viewBox')!.split(' ').map(Number)
  const size = Number(map.querySelector('text[data-label]')!.getAttribute('font-size'))
  expect(size * 320 / width).toBeGreaterThanOrEqual(11)
})

test('the admin variant names every top-level folder and its readers for screen readers', () => {
  render(<AccessMapPicture admin folders={[folder('Archive', 1, []), folder('Finance', 4, ['finance_user'])]} />)
  expect(screen.getByRole('img', { name: 'Top-level folders: Archive, Finance' })).toBeTruthy()
  expect(within(screen.getByRole('list')).getAllByRole('listitem').map(item => item.textContent)).toEqual([
    'Archive: 1 file. Files placed directly here can be read by nobody.',
    'Finance: 4 files. Files placed directly here can be read by finance_user.'])
})

test('the empty chat shows the map from /api/me/access-map', async () => {
  history.replaceState(null, '', '/')
  const request = vi.fn(async (url: string) => {
    if (url === '/api/me') return Response.json({ username: 'rohan', roles: ['Employee'], csrf_token: crypto.randomUUID() })
    if (url === '/api/health') return Response.json({ status: 'ok' })
    if (url === '/api/upload/folders') return Response.json([])
    if (url === '/api/me/access-map') return Response.json({ admin: false, lit: [folder('HR', 2), folder('Policies', 5)] })
    throw new Error(`Unexpected request ${url}`)
  })
  vi.stubGlobal('fetch', request)
  render(<App />)
  const map = await screen.findByRole('img', { name: 'Folders with files you can read: HR, Policies' })
  expect(screen.getByText('Lit: has files you can read')).toBeTruthy()
  expect(screen.queryByText(/locked for you/)).toBeNull()
  expect(labels(map)).toEqual(['HR', 'Policies'])
  expect(request.mock.calls.filter(([url]) => url === '/api/me/access-map')).toHaveLength(1)
})
