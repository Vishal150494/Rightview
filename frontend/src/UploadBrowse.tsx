import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import {
  ChevronDown, ChevronLeft, ChevronRight, Ellipsis, FileText, Folder, FolderOpen,
  Eye, Globe, Grid2X2, List, Lock, Plus, Search, Upload, Users,
} from 'lucide-react'
import { Menu } from '@base-ui/react/menu'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError, sessionKey, type Identity } from './api/client'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import type { components } from './api/schema'
import { Button } from './components/ui/button'
import { SelectionBar } from './DeleteFiles'
import { DeleteFolder, EditFolderAccess, FolderPeoplePicker } from './FolderAccess'
import { dialogPopup, usePeople, type FolderPeople } from './folderPeople'
import amberFolder from './assets/illustrations/folder-3d-amber.svg?no-inline'
import navyFolder from './assets/illustrations/folder-3d-navy.svg?no-inline'
import slateFolder from './assets/illustrations/folder-3d-slate.svg?no-inline'
import tealFolder from './assets/illustrations/folder-3d-teal.svg?no-inline'

type UploadFolder = components['schemas']['UploadFolder']
type Entry = components['schemas']['FileEntry'] & { view_only?: boolean }
export type FileAction = 'replace' | 'move' | 'delete'
type View = 'list' | 'grid'

const card = 'min-w-0 rounded-[14px] border border-border bg-card shadow-card'
const sectionLabel = 'text-xs/4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground'
const pill = 'inline-flex min-h-6 min-w-0 items-center gap-1 rounded-full px-2 text-xs font-medium'
const menuItem = 'flex min-h-11 cursor-default items-center rounded-lg px-3 outline-none data-highlighted:bg-muted [overflow-wrap:anywhere]'
const focusRing = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'
// Long folders scroll inside this box so the page keeps the folders and header in reach.
const fileBox = 'max-h-[min(60svh,640px)] min-w-0 overflow-y-auto'

const dayMonth = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const fullDate = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })

function sizeLabel(bytes: number | null) {
  if (bytes == null) return '—'
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return Math.round(bytes / 1024) + ' KB'
  return Number((bytes / 1024 ** 2).toFixed(1)) + ' MB'
}

function MenuPanel({ children }: { children: ReactNode }) {
  return <Menu.Portal>
    <Menu.Positioner align="end" sideOffset={4} collisionPadding={8} className="z-40">
      <Menu.Popup className={card + ' max-h-[var(--available-height)] max-w-[min(320px,var(--available-width))] min-w-36 overflow-y-auto p-1 text-sm text-card-foreground outline-none'}>
        {children}
      </Menu.Popup>
    </Menu.Positioner>
  </Menu.Portal>
}

// The tree lists this many files per folder; the file list on the right shows the rest.
const treeFiles = 25
type TreeRow = { id: string, folder: string, file?: Entry, more?: number }

function FolderTree({ folders, files, selected, select, picked, pickFile }: {
  folders: UploadFolder[], files: Entry[], selected: string, select: (folder: string) => void,
  picked: number | null, pickFile: (file: Entry) => void,
}) {
  const paths = new Set(folders.map(folder => folder.folder))
  const parentOf = (path: string) => {
    let parent = path.slice(0, Math.max(0, path.lastIndexOf('/')))
    while (parent && !paths.has(parent)) parent = parent.slice(0, Math.max(0, parent.lastIndexOf('/')))
    return parent
  }
  const ancestors = (path: string) => {
    const list: string[] = []
    for (let parent = parentOf(path); parent; parent = parentOf(parent)) list.push(parent)
    return list
  }
  const children = new Map<string, UploadFolder[]>()
  for (const folder of folders) {
    const parent = parentOf(folder.folder)
    const siblings = children.get(parent) ?? []
    siblings.push(folder)
    children.set(parent, siblings)
  }
  const filesIn = new Map<string, Entry[]>()
  for (const file of [...files].sort((a, b) => a.name.localeCompare(b.name))) {
    filesIn.set(file.folder, [...filesIn.get(file.folder) ?? [], file])
  }
  // Subfolders first, then the files directly in the folder, so the count beside it always adds up.
  function rowsIn(parent: string): TreeRow[] {
    const direct = parent ? filesIn.get(parent) ?? [] : []
    const rows: TreeRow[] = (children.get(parent) ?? []).map(folder => ({ id: folder.folder, folder: folder.folder }))
    for (const file of direct.slice(0, treeFiles)) rows.push({ id: 'file:' + file.file_id, folder: parent, file })
    if (direct.length > treeFiles) rows.push({ id: 'more:' + parent, folder: parent, more: direct.length - treeFiles })
    return rows
  }
  const [expanded, setExpanded] = useState(() => new Set(ancestors(selected)))
  const [focused, setFocused] = useState(selected)
  const [shown, setShown] = useState(selected)
  if (shown !== selected) {
    // A folder picked elsewhere (cards, breadcrumb) opens its ancestors so it stays visible here.
    setShown(selected)
    setFocused(picked === null ? selected : 'file:' + picked)
    setExpanded(current => new Set([...current, ...ancestors(selected)]))
  }
  const items = useRef(new Map<string, HTMLLIElement>())
  const visible: TreeRow[] = []
  const walk = (parent: string) => {
    for (const row of rowsIn(parent)) {
      visible.push(row)
      if (row.id === row.folder && expanded.has(row.id)) walk(row.id)
    }
  }
  walk('')
  const tabStop = [focused, selected].find(id => visible.some(row => row.id === id)) ?? visible[0]?.id

  function toggle(path: string, open = !expanded.has(path)) {
    setExpanded(current => {
      const next = new Set(current)
      if (open) next.add(path)
      else next.delete(path)
      return next
    })
  }
  function focus(path: string) {
    setFocused(path)
    items.current.get(path)?.focus()
  }
  function activate(row: TreeRow) {
    if (row.file) pickFile(row.file)
    else select(row.folder)
  }
  function keyDown(event: KeyboardEvent<HTMLLIElement>, row: TreeRow) {
    if (event.target !== event.currentTarget) return
    const index = visible.findIndex(item => item.id === row.id)
    const isFolder = row.id === row.folder
    const kids = isFolder ? rowsIn(row.id) : []
    const open = isFolder && expanded.has(row.id)
    const parent = isFolder ? parentOf(row.id) : row.folder
    if (event.key === 'ArrowDown') { if (index < visible.length - 1) focus(visible[index + 1].id) }
    else if (event.key === 'ArrowUp') { if (index > 0) focus(visible[index - 1].id) }
    else if (event.key === 'ArrowRight') { if (kids.length) { if (open) focus(kids[0].id); else toggle(row.id, true) } }
    else if (event.key === 'ArrowLeft') { if (kids.length && open) toggle(row.id, false); else if (parent) focus(parent) }
    else if (event.key === 'Home') focus(visible[0].id)
    else if (event.key === 'End') focus(visible[visible.length - 1].id)
    else if (event.key === 'Enter' || event.key === ' ') activate(row)
    else return
    event.preventDefault()
  }

  function branch(parent: string, level: number): ReactNode {
    return rowsIn(parent).map(row => {
      const folder = row.id === row.folder ? folders.find(item => item.folder === row.id) : undefined
      const current = folder ? row.id === selected : !!row.file && row.file.file_id === picked
      const kids = !!folder && rowsIn(row.id).length > 0
      const open = expanded.has(row.id)
      const Icon = folder ? current ? FolderOpen : Folder : FileText
      const label = folder ? parent ? row.id.slice(parent.length + 1) : row.id
        : row.file ? row.file.name : row.more + ' more ' + (row.more === 1 ? 'file' : 'files') + ', show all'
      return <li key={row.id} role="treeitem" aria-level={level} aria-selected={current} aria-expanded={kids ? open : undefined}
        aria-label={folder ? row.id : label} tabIndex={row.id === tabStop ? 0 : -1}
        ref={element => { if (element) items.current.set(row.id, element); else items.current.delete(row.id) }}
        onKeyDown={event => keyDown(event, row)}
        onFocus={event => { if (event.target === event.currentTarget) setFocused(row.id) }}
        className="rounded-lg outline-none [&:focus-visible>div]:outline-2 [&:focus-visible>div]:-outline-offset-2 [&:focus-visible>div]:outline-ring">
        <div className={'flex min-h-11 cursor-default items-center gap-1 rounded-lg pr-2 text-sm hover:bg-muted' + (current ? ' bg-secondary text-secondary-foreground' : '')}
          onClick={() => { setFocused(row.id); activate(row) }}>
          {kids ? <button type="button" tabIndex={-1} aria-expanded={open} aria-label={(open ? 'Collapse ' : 'Expand ') + row.id}
            className={'grid size-11 shrink-0 place-items-center rounded-lg hover:bg-muted ' + focusRing}
            onClick={event => { event.stopPropagation(); toggle(row.id) }}>
            <ChevronRight aria-hidden="true" className={'size-4 motion-safe:transition-transform' + (open ? ' rotate-90' : '')} />
          </button> : <span aria-hidden="true" className={(folder ? 'size-11' : 'size-3') + ' shrink-0'} />}
          <Icon className={'size-4 shrink-0' + (folder ? '' : ' text-subtle-foreground')} aria-hidden="true" />
          <span className={'min-w-0 flex-1 [overflow-wrap:anywhere]' + (folder ? ' font-mono' : ' py-1 text-xs')}>{label}</span>
          {folder && <span className={pill + ' shrink-0 bg-muted text-muted-foreground'} title={folder.total_files + (folder.total_files === 1 ? ' file' : ' files') + ', subfolders included'}>{folder.total_files}</span>}
        </div>
        {kids && open && <ul role="group" className="pl-4">{branch(row.id, level + 1)}</ul>}
      </li>
    })
  }

  return <ul role="tree" aria-label="Folders you can add to" className="min-w-0">{branch('', 1)}</ul>
}

function FolderPanel({ narrow, children }: { narrow: boolean, children: ReactNode }) {
  const [open, setOpen] = useState(false)
  if (!narrow) return <aside className={card + ' space-y-2 self-start p-3'} aria-labelledby="upload-folder-tree">
    <h2 id="upload-folder-tree" className={sectionLabel}>Folders you can add to</h2>
    {children}
  </aside>
  return <section className={card + ' space-y-2 p-3'} aria-labelledby="upload-folder-card">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 id="upload-folder-card" className={sectionLabel}>Folders</h2>
      <Button variant="outline" aria-expanded={open} aria-controls="upload-folder-card-tree" onClick={() => setOpen(!open)}>
        <ChevronDown aria-hidden="true" className={open ? 'rotate-180' : ''} />{open ? 'Hide folders' : 'Show folders'}
      </Button>
    </div>
    <div id="upload-folder-card-tree" hidden={!open}>{children}</div>
  </section>
}

function FolderRail({ folders, selected, select }: {
  folders: UploadFolder[], selected: string, select: (folder: string) => void,
}) {
  const rail = useRef<HTMLUListElement>(null)
  const [edges, setEdges] = useState({ start: true, end: true })

  useEffect(() => {
    const list = rail.current!
    function checkEdges() {
      const start = list.scrollLeft <= 1
      const end = list.scrollLeft + list.clientWidth >= list.scrollWidth - 1
      setEdges(previous => previous.start === start && previous.end === end ? previous : { start, end })
    }
    checkEdges()
    list.addEventListener('scroll', checkEdges, { passive: true })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(checkEdges)
    observer?.observe(list)
    if (list.firstElementChild) observer?.observe(list.firstElementChild)
    return () => {
      list.removeEventListener('scroll', checkEdges)
      observer?.disconnect()
    }
  }, [folders])

  function scroll(direction: number) {
    const list = rail.current
    const first = list?.children[0] as HTMLElement | undefined
    const next = list?.children[1] as HTMLElement | undefined
    if (first && next) list?.scrollBy({ left: direction * (next.offsetLeft - first.offsetLeft) })
  }

  return <section className="min-w-0">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className={sectionLabel}>Recent folders · newest upload first</h2>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="icon" variant="outline" className="rounded-full" aria-label="Scroll folders left" disabled={edges.start} onClick={() => scroll(-1)}><ChevronLeft aria-hidden="true" /></Button>
        <Button size="icon" variant="outline" className="rounded-full" aria-label="Scroll folders right" disabled={edges.end} onClick={() => scroll(1)}><ChevronRight aria-hidden="true" /></Button>
      </div>
    </div>
    <ul ref={rail} aria-label="Recent folders" className="relative flex snap-x snap-mandatory gap-3 overflow-x-auto scroll-smooth px-1 pb-4 pt-3 motion-reduce:scroll-auto">
      {folders.map(folder => {
        const count = folder.total_files
        const parts = folder.folder.split('/')
        const image = !count ? slateFolder : folder.everyone ? amberFolder : folder.personal_owner ? navyFolder : tealFolder
        const Icon = folder.everyone ? Globe : folder.personal_owner ? Lock : Users
        const remaining = folder.readers.length - 2
        const readers = folder.everyone ? 'Everyone' : (folder.readers.slice(0, 2).join(', ') || 'Nobody') + (remaining > 0 ? ' +' + remaining : '')
        const meta = count
          ? count + (count === 1 ? ' file' : ' files') + (folder.last_added_at ? ' · ' + dayMonth.format(new Date(folder.last_added_at)) : '')
          : folder.created ? 'Empty · new' : 'Empty'
        const current = folder.folder === selected
        return <li key={folder.folder} className="w-[136px] shrink-0 snap-start md:w-[200px]">
          <button type="button" aria-pressed={current} onClick={() => select(folder.folder)}
            className={'flex h-full w-full flex-col items-start gap-1.5 rounded-[20px] bg-card p-3.5 text-left shadow-card hover:shadow-raised motion-safe:transition motion-safe:hover:-translate-y-0.5 ' + focusRing + (current ? ' border-2 border-primary' : ' border border-border')}>
            <img src={image} alt="" className="h-16 w-full object-contain" />
            <span className="text-sm font-semibold [overflow-wrap:anywhere]">{parts.slice(-2).join(' · ')}</span>
            <span className="text-xs text-subtle-foreground">{meta}</span>
            <span className="flex flex-wrap gap-1">
              <span className={pill + (folder.everyone ? ' bg-warning-soft text-warning-foreground' : ' bg-secondary text-secondary-foreground')}>
                <Icon className="size-3 shrink-0" aria-hidden="true" />
                <span className="min-w-0 [overflow-wrap:anywhere]">{readers}</span>
              </span>
              {folder.readers_vary && <span className={pill + ' bg-warning-soft text-warning-foreground'}>Varies inside</span>}
            </span>
          </button>
        </li>
      })}
    </ul>
  </section>
}

function FileName({ file }: { file: Entry }) {
  return <div className="min-w-0 [overflow-wrap:anywhere]">
    <div className="font-medium">{file.name}</div>
    {file.status === 'unreadable' && file.reason && <div className="font-mono text-xs text-destructive">{file.reason}</div>}
    {file.has_override && <span className={pill + ' bg-muted text-muted-foreground'}>Access set by admin</span>}
  </div>
}

function FileStatus({ status }: { status: string }) {
  const label = status === 'ready' ? 'Ready'
    : status === 'pending' ? 'Processing'
    : status === 'unreadable' ? 'Unreadable'
    : status === 'missing' ? 'Missing from the store. Replace it to restore it.'
    : 'Changed outside Rightview. Replace it to restore it.'
  const colour = status === 'ready' ? 'bg-success-soft text-success'
    : status === 'pending' ? 'bg-warning-soft text-warning-foreground'
    : 'bg-destructive-soft text-destructive'
  return <span className={pill + ' ' + colour}>{label}</span>
}

type OpenAction = (kind: FileAction, file: Entry, trigger: HTMLElement) => void

function FileActions({ file, open }: { file: Entry, open: OpenAction }) {
  const trigger = useRef<HTMLButtonElement>(null)
  return <Menu.Root>
    <Menu.Trigger ref={trigger} aria-label={'Actions for ' + file.name}
      render={<Button variant="ghost" size="icon" />}><Ellipsis aria-hidden="true" /></Menu.Trigger>
    <MenuPanel>
      {(['replace', 'move', 'delete'] as const).map(kind =>
        <Menu.Item key={kind} className={menuItem + (kind === 'delete' ? ' text-destructive' : '')}
          onClick={() => open(kind, file, trigger.current!)}>{kind[0].toUpperCase() + kind.slice(1)}</Menu.Item>
      )}
    </MenuPanel>
  </Menu.Root>
}

function FileList({ files, view, open, search = false, picked = null, selection }: {
  files: Entry[], view: View, open: OpenAction, search?: boolean, picked?: number | null,
  selection?: { ids: number[], toggle: (id: number) => void },
}) {
  const box = (file: Entry) => selection && <label className="-my-2 grid size-11 shrink-0 cursor-pointer place-items-center">
    <input type="checkbox" className="size-4" aria-label={'Select ' + file.name} checked={selection.ids.includes(file.file_id)} onChange={() => selection.toggle(file.file_id)} />
  </label>
  const pickedRow = useRef<HTMLElement | null>(null)
  useEffect(() => { if (picked !== null) pickedRow.current?.scrollIntoView?.({ block: 'nearest' }) }, [picked, files.length])
  const mark = (file: Entry) => file.file_id === picked
    ? { ref: (element: HTMLElement | null) => { if (element) pickedRow.current = element }, 'aria-current': true as const } : {}
  const tint = (file: Entry) => file.status === 'unreadable' ? ' bg-destructive-soft' : file.file_id === picked ? ' bg-secondary scroll-mb-24 md:scroll-mb-0' : ''
  const [mobile, setMobile] = useState(() => window.innerWidth < 768)
  useEffect(() => {
    const resize = () => setMobile(window.innerWidth < 768)
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  if (view === 'grid') return <div className={fileBox + ' p-1'}><ul className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-3">
    {files.map(file => <li key={file.file_id} {...mark(file)} className={card + ' flex flex-col gap-2 p-3' + tint(file)}>
      <div className="grid h-[92px] place-items-center rounded-lg bg-muted"><FileText aria-hidden="true" className="size-10 text-primary" /></div>
      <div className="flex min-w-0 items-center">{box(file)}<FileName file={file} /></div>
      <p className="font-mono text-xs text-subtle-foreground [overflow-wrap:anywhere]">{file.folder}</p>
      <p className="text-sm text-subtle-foreground [overflow-wrap:anywhere]">{sizeLabel(file.size_bytes)} · {file.added_at ? fullDate.format(new Date(file.added_at)) : '—'} · {file.added_by ?? '—'}</p>
      <div className="mt-auto flex items-center justify-between gap-2">
        <FileStatus status={file.status} />{file.view_only ? <span className={pill + " bg-secondary text-secondary-foreground"}><Eye className="size-3" />View only</span> : <FileActions file={file} open={open} />}
      </div>
    </li>)}
  </ul></div>

  if (mobile) return <div className={fileBox}><ul className="min-w-0">
    {files.map(file => <li key={file.file_id} {...mark(file)} className={'flex min-w-0 items-start gap-2 border-b py-3 last:border-b-0' + tint(file)}>
      {box(file)}
      <div className="min-w-0 flex-1 space-y-1">
        <FileName file={file} />
        {search && <p className="font-mono text-xs text-subtle-foreground [overflow-wrap:anywhere]">{file.folder}</p>}
        <p className="text-sm text-subtle-foreground [overflow-wrap:anywhere]">{sizeLabel(file.size_bytes)} · {file.added_at ? fullDate.format(new Date(file.added_at)) : '—'} · {file.added_by ?? '—'}</p>
        <FileStatus status={file.status} />
      </div>
      {file.view_only ? <span className={pill + ' bg-secondary text-secondary-foreground'}><Eye className="size-3" />View only</span> : <FileActions file={file} open={open} />}
    </li>)}
  </ul></div>

  return <div className={fileBox + ' relative overflow-x-auto'}>
    <table className="w-full min-w-[640px] text-left text-sm">
      <thead className="sticky top-0 z-10 bg-card text-subtle-foreground shadow-[inset_0_-1px_var(--border)]">
        <tr className="border-b">
          {selection && <th scope="col" className="w-11"><span className="sr-only">Select</span></th>}
          <th scope="col" className="w-[30%] p-2 font-medium">Name</th>
          <th scope="col" className="p-2 text-right font-medium">Size</th>
          <th scope="col" className="p-2 font-medium">Added</th>
          <th scope="col" className="p-2 font-medium">Added by</th>
          <th scope="col" className="w-[24%] p-2 font-medium">Status</th>
          <th scope="col"><span className="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {files.map(file => <tr key={file.file_id} {...mark(file)} className={'border-b last:border-b-0' + tint(file)}>
          {selection && <td className="align-middle">{box(file)}</td>}
          <td className="p-2"><div className="flex items-start gap-2"><FileText aria-hidden="true" className="size-5 shrink-0 text-primary" /><div><FileName file={file} />{search && <p className="font-mono text-xs text-subtle-foreground [overflow-wrap:anywhere]">{file.folder}</p>}</div></div></td>
          <td className="whitespace-nowrap p-2 text-right">{sizeLabel(file.size_bytes)}</td>
          <td className="whitespace-nowrap p-2">{file.added_at ? fullDate.format(new Date(file.added_at)) : '—'}</td>
          <td className="p-2 [overflow-wrap:anywhere]">{file.added_by ?? '—'}</td>
          <td className="p-2"><FileStatus status={file.status} /></td>
          <td>{file.view_only ? <span className={pill + " bg-secondary text-secondary-foreground"}><Eye className="size-3" />View only</span> : <FileActions file={file} open={open} />}</td>
        </tr>)}
      </tbody>
    </table>
  </div>
}

export function UploadBrowse({ folders, folder, allFiles, loading, readers, selectFolder, view, setView, openAction, openUpload }: {
  folders: UploadFolder[], folder: UploadFolder, allFiles: Entry[], loading: boolean, readers: string,
  selectFolder: (folder: string) => void, view: View, setView: (view: View) => void, openAction: OpenAction, openUpload: () => void,
}) {
  const files = allFiles.filter(file => file.folder === folder.folder)
  const [picked, setPicked] = useState<number | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const [checked, setChecked] = useState<number[]>([])
  useEffect(() => { setChecked([]) }, [folder.folder])
  const cache = useQueryClient()
  const username = cache.getQueryData<Identity>(sessionKey)?.username
  const [searchText, setSearchText] = useState('')
  const [query, setQuery] = useState('')
  const [newFolder, setNewFolder] = useState(false)
  const [parent, setParent] = useState(folder.folder)
  const [folderName, setFolderName] = useState('')
  const [folderError, setFolderError] = useState('')
  const [creating, setCreating] = useState(false)
  const [editAccess, setEditAccess] = useState(false)
  // An empty parent means a new top-level folder with its own readers (D82).
  const top = parent === ''
  const [people, setPeople] = useState<FolderPeople>({ readers: [], everyone: false, adders: [] })
  const peopleList = usePeople(newFolder && top)
  const candidate = top ? folderName.trim() : parent + '/' + folderName.trim()
  const validName = !!folderName.trim() && !folderName.includes('/')
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(searchText.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [searchText])
  const active = searchText.trim().length >= 2
  const search = useQuery({
    queryKey: ['files', 'search', username, query],
    queryFn: () => api(cache, '/api/files/search', 'GET', { q: query }),
    enabled: active && query.length >= 2 && query === searchText.trim(),
    retry: false,
  })
  const audience = useQuery({
    queryKey: ['folder-audience', username, candidate],
    queryFn: () => api(cache, '/api/upload/audience', 'GET', { folder: candidate }),
    enabled: newFolder && validName && !top,
    retry: false,
  })
  async function createFolder() {
    if (!validName || creating) return
    setCreating(true)
    setFolderError('')
    try {
      await api(cache, '/api/folders', 'POST', top ? { folder: candidate, ...people } : { folder: candidate })
      await cache.invalidateQueries({ queryKey: ['upload', 'folders'] })
      selectFolder(candidate)
      setSearchText('')
      setQuery('')
      setNewFolder(false)
    } catch (error) {
      setFolderError(error instanceof ApiError ? error.detail : 'Request failed')
    } finally {
      setCreating(false)
    }
  }
  const results = query === searchText.trim() ? search.data ?? [] : []
  const groups = new Map<string, number>()
  for (const file of results) groups.set(file.folder, (groups.get(file.folder) ?? 0) + 1)
  const path = folder.folder.split('/')
  const uploadButton = <Button onClick={openUpload}><Upload aria-hidden="true" /> Upload PDFs</Button>
  const mobileActions = document.getElementById('upload-mobile-actions')
  const [narrow, setNarrow] = useState(() => window.innerWidth < 1024)
  useEffect(() => {
    const resize = () => setNarrow(window.innerWidth < 1024)
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  const tree = <FolderTree folders={[...folders].sort((a, b) => a.folder.localeCompare(b.folder))} files={allFiles}
    selected={folder.folder} select={name => { setPicked(null); selectFolder(name) }}
    picked={picked} pickFile={file => { selectFolder(file.folder); setPicked(file.file_id) }} />
  function openNewFolder() {
    setParent(folder.folder); setFolderName(''); setFolderError(''); setNewFolder(true)
    setPeople({ readers: [], everyone: false, adders: [] })
  }
  return <>
    {mobileActions && createPortal(<Button variant="ghost" size="icon" aria-label="New folder" onClick={openNewFolder}><Plus aria-hidden="true" /></Button>, mobileActions)}
    <header className="space-y-3">
      <div>
        <h1 className="text-2xl font-semibold">Uploads</h1>
        <p className="text-sm text-subtle-foreground">Reader labels apply to files placed directly in each folder.</p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="relative min-w-0 flex-1">
          <Label htmlFor="search-files" className="sr-only">Search files</Label>
          <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-3 size-5 text-subtle-foreground" />
          <Input id="search-files" className="h-11 pl-10" placeholder="Search files you can read" value={searchText} onChange={event => setSearchText(event.target.value)} />
        </div>
        <div role="group" aria-label="View" className="flex gap-1">
          <Button variant={view === 'grid' ? 'secondary' : 'outline'} size="icon" aria-label="Grid view" aria-pressed={view === 'grid'} onClick={() => setView('grid')}><Grid2X2 aria-hidden="true" /></Button>
          <Button variant={view === 'list' ? 'secondary' : 'outline'} size="icon" aria-label="List view" aria-pressed={view === 'list'} onClick={() => setView('list')}><List aria-hidden="true" /></Button>
        </div>
        <div className="hidden md:block"><Button variant="outline" onClick={openNewFolder}><Plus aria-hidden="true" /> New folder</Button></div>
        <div className="hidden md:block">{uploadButton}</div>
      </div>
    </header>
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4 pb-20 md:pb-0 lg:grid-cols-[260px_minmax(0,1fr)]">
      {!narrow && <FolderPanel narrow={false}>{tree}</FolderPanel>}
      <div className="min-w-0 space-y-3">
        {active ? <div className="space-y-3">
          {query !== searchText.trim() || search.isPending ? <p role="status">Searching…</p>
            : search.isError ? <p role="alert">{search.error instanceof ApiError ? search.error.detail : 'Request failed'}</p>
            : <>
              <div className="flex flex-wrap items-center gap-2">
                <p role="status">{results.length} files match “{query}” in files you can read</p>
                {[...groups].map(([name, count]) => <span key={name} className={pill + ' bg-secondary text-secondary-foreground font-mono'}>{name} · {count}</span>)}
                <Button variant="link" onClick={() => { setSearchText(''); setQuery('') }}>Clear search</Button>
              </div>
              {results.length ? <div className={card + ' p-4'}><FileList files={results} view={view} open={openAction} search /></div>
                : <div className={card + ' space-y-2 p-4'}><h2 className="font-semibold">No matches</h2><p>No files you can read match “{query}”.</p></div>}
              <p className="text-sm text-subtle-foreground">Replacing, moving or deleting requires read access to the file and permission to add to its folder. Moving also requires permission to add to the destination. Search covers names, folders and who added a file, never file contents.</p>
            </>}
        </div> : <>
        {narrow && <FolderPanel narrow>{tree}</FolderPanel>}
        <FolderRail folders={folders} selected={folder.folder} select={selectFolder} />
        <nav aria-label="Breadcrumb">
          <ol className="flex flex-wrap items-center gap-x-1 font-mono text-sm text-subtle-foreground">
            {path.map((segment, i) => {
              const ancestor = path.slice(0, i + 1).join('/')
              const current = i === path.length - 1
              return <li key={ancestor} className="flex min-h-11 min-w-0 items-center gap-1 [overflow-wrap:anywhere]">
                {i > 0 && <span aria-hidden="true">/</span>}
                {folders.some(item => item.folder === ancestor) && !current
                  ? <a href={'#' + encodeURIComponent(ancestor)} className={'flex min-h-11 min-w-11 items-center justify-center px-1 underline ' + focusRing}
                      onClick={event => { event.preventDefault(); selectFolder(ancestor) }}>{segment}</a>
                  : <span aria-current={current ? 'location' : undefined}>{segment}</span>}
              </li>
            })}
          </ol>
        </nav>
        <section className={card + ' space-y-4 p-4'}>
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 [overflow-wrap:anywhere]">
              <h2 ref={heading} tabIndex={-1} className="text-xl font-semibold outline-none">Files in <span className="font-mono">{folder.folder}</span></h2>
              <p className="text-sm text-subtle-foreground">Files placed directly here can be read by {readers}</p>
              {folder.readers_vary && <p className="text-sm text-subtle-foreground">Some files or subfolders inside have other readers.</p>}
            </div>
            <div className="flex flex-wrap items-start gap-2">
              {folder.can_edit_access && <Button variant="outline" onClick={() => setEditAccess(true)}><Users aria-hidden="true" /> Edit access</Button>}
              {folder.can_delete && <DeleteFolder folder={folder.folder}
                empty={!folder.total_files && !folders.some(item => item.folder.startsWith(folder.folder + '/'))}
                onDeleted={async () => {
                  const parent = folder.folder.slice(0, Math.max(0, folder.folder.lastIndexOf('/')))
                  selectFolder(folders.find(item => item.folder === parent)?.folder ?? folders.find(item => item.folder !== folder.folder)?.folder ?? '')
                  await cache.invalidateQueries({ queryKey: ['upload', 'folders'] })
                  window.setTimeout(() => heading.current?.focus())
                }} />}
            </div>
          </div>
          <SelectionBar key={folder.folder} files={files} selected={files.filter(file => checked.includes(file.file_id))} setSelected={setChecked}
                onDone={() => window.setTimeout(() => heading.current?.focus())} />
          {loading ? <p role="status" className="text-sm text-subtle-foreground">Loading…</p>
            : files.length ? <>
              <FileList files={files} view={view} open={openAction} picked={picked} selection={{ ids: checked,
                toggle: id => setChecked(current => current.includes(id) ? current.filter(item => item !== id) : [...current, id]) }} />
            </>
            : folder.total_files > 0 ? <div className="space-y-3 py-2 [overflow-wrap:anywhere]">
              <p>No files directly in <span className="font-mono">{folder.folder}</span>. {folder.total_files} {folder.total_files === 1 ? 'file' : 'files'} in its subfolders.</p>
              <div className="flex flex-wrap gap-2">{folders.filter(child => child.folder.startsWith(folder.folder + '/') && !child.folder.slice(folder.folder.length + 1).includes('/') && child.total_files > 0)
                .sort((a, b) => a.folder.localeCompare(b.folder))
                .map(child => <Button key={child.folder} variant="outline" className="max-w-full" aria-label={"Open " + child.folder} onClick={() => selectFolder(child.folder)}><Folder aria-hidden="true" /> <span className="truncate">{child.folder.slice(folder.folder.length + 1)}</span></Button>)}</div>
            </div>
            : <div className="space-y-2 py-4 text-center [overflow-wrap:anywhere]">
              <img src={slateFolder} alt="" className="mx-auto h-20 w-24 object-contain" />
              <h3 className="font-semibold">No files in <span className="font-mono">{folder.folder}</span> yet</h3>
              <p className="text-sm text-subtle-foreground">{readers} can read what you add here.</p>
              <div className="hidden md:block">{uploadButton}</div>
            </div>}
        </section>
        </>}
      </div>
    </div>
    <div className="fixed inset-x-0 bottom-0 z-30 border-t bg-background p-3 md:hidden"><Button className="w-full" onClick={openUpload}><Upload aria-hidden="true" /> Upload PDFs</Button></div>
    <Dialog.Root open={newFolder} onOpenChange={setNewFolder}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Popup className={dialogPopup}>
          <Dialog.Title className="font-semibold">New folder</Dialog.Title>
          <div className="space-y-2"><Label htmlFor="folder-parent">Inside</Label><select id="folder-parent" className="h-11 w-full rounded-lg border border-input bg-transparent px-2.5" value={parent} onChange={event => setParent(event.target.value)}><option value="">Top level (new main folder)</option>{folders.map(item => <option key={item.folder}>{item.folder}</option>)}</select></div>
          <div className="space-y-2"><Label htmlFor="folder-name">Folder name</Label><Input id="folder-name" required className="h-11" value={folderName} onChange={event => setFolderName(event.target.value)} /></div>
          {folderName && <p className="font-mono text-sm">{candidate}</p>}
          {folderName && !validName && <p className="text-destructive">Enter a folder name without /.</p>}
          {!top && validName && audience.data && <p>Who can read it: {audience.data.everyone ? 'Everyone' : audience.data.usernames.join(', ') || 'Nobody'}</p>}
          {!top && validName && audience.isError && <p role="alert">{audience.error instanceof ApiError ? audience.error.detail : 'Request failed'}</p>}
          {top && (peopleList.data && username ? <FolderPeoplePicker people={peopleList.data} creator={username} value={people} onChange={setPeople} />
            : peopleList.isError ? <p role="alert">{peopleList.error instanceof ApiError ? peopleList.error.detail : 'Request failed'}</p>
            : <p role="status">Loading people…</p>)}
          {folderError && <p role="alert" className="text-destructive">{folderError}</p>}
          <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button disabled={!validName || creating || (top && !peopleList.data)} onClick={createFolder}>Create folder</Button></div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
    {folder.can_edit_access && <EditFolderAccess folder={folder.folder} open={editAccess} onOpenChange={setEditAccess} />}
  </>
}
