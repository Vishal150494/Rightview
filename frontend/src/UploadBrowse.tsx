import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ChevronDown, ChevronLeft, ChevronRight, Ellipsis, FileText, Folder, FolderOpen,
  Globe, Grid2X2, List, Lock, Upload, Users,
} from 'lucide-react'
import { Menu } from '@base-ui/react/menu'
import type { components } from './api/schema'
import { Button } from './components/ui/button'
import amberFolder from './assets/illustrations/folder-3d-amber.svg?no-inline'
import navyFolder from './assets/illustrations/folder-3d-navy.svg?no-inline'
import slateFolder from './assets/illustrations/folder-3d-slate.svg?no-inline'
import tealFolder from './assets/illustrations/folder-3d-teal.svg?no-inline'

type UploadFolder = components['schemas']['UploadFolder']
type Entry = components['schemas']['FileEntry']
export type FileAction = 'replace' | 'move' | 'delete'
type View = 'list' | 'grid'

const card = 'min-w-0 rounded-[14px] border border-border bg-card shadow-card'
const sectionLabel = 'text-xs/4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground'
const pill = 'inline-flex min-h-6 min-w-0 items-center gap-1 rounded-full px-2 text-xs font-medium'
const menuItem = 'flex min-h-11 cursor-default items-center rounded-lg px-3 outline-none data-highlighted:bg-muted [overflow-wrap:anywhere]'
const focusRing = 'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'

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

function FolderTree({ folders, selected, select }: {
  folders: UploadFolder[], selected: string, select: (folder: string) => void,
}) {
  const paths = new Set(folders.map(folder => folder.folder))
  const children = new Map<string, UploadFolder[]>()
  for (const folder of folders) {
    let parent = folder.folder.slice(0, Math.max(0, folder.folder.lastIndexOf('/')))
    while (parent && !paths.has(parent)) parent = parent.slice(0, Math.max(0, parent.lastIndexOf('/')))
    const siblings = children.get(parent) ?? []
    siblings.push(folder)
    children.set(parent, siblings)
  }

  function branch(parent: string) {
    const entries = children.get(parent)
    if (!entries) return null
    return <ul className={parent ? 'pl-5' : ''}>
      {entries.map(folder => {
        const current = folder.folder === selected
        const Icon = current ? FolderOpen : Folder
        const label = parent ? folder.folder.slice(parent.length + 1) : folder.folder
        return <li key={folder.folder}>
          <button type="button" aria-current={current || undefined} aria-label={folder.folder}
            className={'flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-sm hover:bg-muted ' + focusRing + (current ? ' bg-secondary text-secondary-foreground' : '')}
            onClick={() => select(folder.folder)}>
            <Icon className="size-4 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 font-mono [overflow-wrap:anywhere]">{label}</span>
            <span className={pill + ' shrink-0 bg-muted text-muted-foreground'}>{folder.file_count ?? 0}</span>
          </button>
          {branch(folder.folder)}
        </li>
      })}
    </ul>
  }

  return <aside className={card + ' hidden space-y-2 self-start p-3 lg:block'} aria-labelledby="upload-folder-tree">
    <h2 id="upload-folder-tree" className={sectionLabel}>Folders you can add to</h2>
    {branch('')}
  </aside>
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
        <Menu.Root>
          <Menu.Trigger render={<Button variant="outline" />}><Folder aria-hidden="true" /> All folders ({folders.length}) <ChevronDown aria-hidden="true" /></Menu.Trigger>
          <MenuPanel>
            {folders.map(folder => <Menu.Item key={folder.folder} className={menuItem + ' font-mono'} onClick={() => select(folder.folder)}>{folder.folder}</Menu.Item>)}
          </MenuPanel>
        </Menu.Root>
        <Button size="icon" variant="outline" className="rounded-full" aria-label="Scroll folders left" disabled={edges.start} onClick={() => scroll(-1)}><ChevronLeft aria-hidden="true" /></Button>
        <Button size="icon" variant="outline" className="rounded-full" aria-label="Scroll folders right" disabled={edges.end} onClick={() => scroll(1)}><ChevronRight aria-hidden="true" /></Button>
      </div>
    </div>
    <ul ref={rail} aria-label="Recent folders" className="relative flex snap-x snap-mandatory gap-3 overflow-x-auto scroll-smooth px-1 pb-4 pt-3 motion-reduce:scroll-auto">
      {folders.map(folder => {
        const count = folder.file_count ?? 0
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
            <span className={pill + (folder.everyone ? ' bg-warning-soft text-warning-foreground' : ' bg-secondary text-secondary-foreground')}>
              <Icon className="size-3 shrink-0" aria-hidden="true" />
              <span className="min-w-0 [overflow-wrap:anywhere]">{readers}</span>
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

function FileList({ files, view, open }: { files: Entry[], view: View, open: OpenAction }) {
  if (view === 'grid') return <ul className="grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-3">
    {files.map(file => <li key={file.file_id} className={card + ' flex flex-col gap-2 p-3' + (file.status === 'unreadable' ? ' bg-destructive-soft' : '')}>
      <div className="grid h-[92px] place-items-center rounded-lg bg-muted"><FileText aria-hidden="true" className="size-10 text-primary" /></div>
      <FileName file={file} />
      <p className="font-mono text-xs text-subtle-foreground [overflow-wrap:anywhere]">{file.folder}</p>
      <p className="text-sm text-subtle-foreground [overflow-wrap:anywhere]">{sizeLabel(file.size_bytes)} · {file.added_at ? fullDate.format(new Date(file.added_at)) : '—'} · {file.added_by ?? '—'}</p>
      <div className="mt-auto flex items-center justify-between gap-2">
        <FileStatus status={file.status} /><FileActions file={file} open={open} />
      </div>
    </li>)}
  </ul>

  return <div className="relative min-w-0 overflow-x-auto">
    <table className="w-full min-w-[640px] text-left text-sm">
      <thead className="text-subtle-foreground">
        <tr className="border-b">
          <th scope="col" className="w-[30%] p-2 font-medium">Name</th>
          <th scope="col" className="p-2 text-right font-medium">Size</th>
          <th scope="col" className="p-2 font-medium">Added</th>
          <th scope="col" className="p-2 font-medium">Added by</th>
          <th scope="col" className="w-[24%] p-2 font-medium">Status</th>
          <th scope="col"><span className="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {files.map(file => <tr key={file.file_id} className={'border-b last:border-b-0' + (file.status === 'unreadable' ? ' bg-destructive-soft' : '')}>
          <td className="p-2"><div className="flex items-start gap-2"><FileText aria-hidden="true" className="size-5 shrink-0 text-primary" /><FileName file={file} /></div></td>
          <td className="whitespace-nowrap p-2 text-right">{sizeLabel(file.size_bytes)}</td>
          <td className="whitespace-nowrap p-2">{file.added_at ? fullDate.format(new Date(file.added_at)) : '—'}</td>
          <td className="p-2 [overflow-wrap:anywhere]">{file.added_by ?? '—'}</td>
          <td className="p-2"><FileStatus status={file.status} /></td>
          <td><FileActions file={file} open={open} /></td>
        </tr>)}
      </tbody>
    </table>
  </div>
}

export function UploadBrowse({ folders, folder, files, loading, readers, selectFolder, view, setView, openAction, openUpload }: {
  folders: UploadFolder[], folder: UploadFolder, files: Entry[], loading: boolean, readers: string,
  selectFolder: (folder: string) => void, view: View, setView: (view: View) => void, openAction: OpenAction, openUpload: () => void,
}) {
  const path = folder.folder.split('/')
  const uploadButton = <Button onClick={openUpload}><Upload aria-hidden="true" /> Upload PDFs</Button>
  return <>
    <header className="space-y-3">
      <div>
        <h1 className="text-2xl font-semibold">Uploads</h1>
        <p className="text-sm text-subtle-foreground">Folders you can add to. Your admin decides who can read each folder.</p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label="View" className="flex gap-1">
          <Button variant={view === 'grid' ? 'secondary' : 'outline'} size="icon" aria-label="Grid view" aria-pressed={view === 'grid'} onClick={() => setView('grid')}><Grid2X2 aria-hidden="true" /></Button>
          <Button variant={view === 'list' ? 'secondary' : 'outline'} size="icon" aria-label="List view" aria-pressed={view === 'list'} onClick={() => setView('list')}><List aria-hidden="true" /></Button>
        </div>
        {uploadButton}
      </div>
    </header>
    <div className="grid min-w-0 gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
      <FolderTree folders={[...folders].sort((a, b) => a.folder.localeCompare(b.folder))} selected={folder.folder} select={selectFolder} />
      <div className="min-w-0 space-y-3">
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
          <div className="[overflow-wrap:anywhere]">
            <h2 className="text-xl font-semibold">Files in <span className="font-mono">{folder.folder}</span></h2>
            <p className="text-sm text-subtle-foreground">Readable by {readers}</p>
          </div>
          {loading ? <p role="status" className="text-sm text-subtle-foreground">Loading…</p>
            : files.length ? <FileList files={files} view={view} open={openAction} />
            : <div className="space-y-2 py-4 text-center [overflow-wrap:anywhere]">
              <img src={slateFolder} alt="" className="mx-auto h-20 w-24 object-contain" />
              <h3 className="font-semibold">No files in <span className="font-mono">{folder.folder}</span> yet</h3>
              <p className="text-sm text-subtle-foreground">{readers} can read what you add here.</p>
              {uploadButton}
            </div>}
        </section>
      </div>
    </div>
  </>
}
