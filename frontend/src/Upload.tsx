import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError, sessionKey, upload, type Identity } from './api/client'
import { Dialog } from '@base-ui/react/dialog'
import { ArrowLeft, Check, FileText, Globe, Info, TriangleAlert, Upload as UploadIcon, X } from 'lucide-react'
import amberFolder from './assets/illustrations/folder-3d-amber.svg?no-inline'
import navyFolder from './assets/illustrations/folder-3d-navy.svg?no-inline'
import slateFolder from './assets/illustrations/folder-3d-slate.svg?no-inline'
import tealFolder from './assets/illustrations/folder-3d-teal.svg?no-inline'
import { UploadBrowse, type FileAction } from './UploadBrowse'
import { UploadLoading, UploadLoadError } from './UploadStatus'
import { Button } from './components/ui/button'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import { Alert, AlertDescription } from './components/ui/alert'

type Folder = components['schemas']['UploadFolder']
type Entry = components['schemas']['FileEntry']
type Audience = components['schemas']['UploadAudience']
type Row = { file: File, folder: string, state: string, existing?: number }
const detail = (error: unknown) => error instanceof ApiError ? error.detail : 'Request failed'
const unreadableMessage = (reason: Entry['reason']) => `Saved but unreadable: ${reason}. Replace it with a readable PDF (scanned PDFs aren't supported yet)`
const join = (base: string, extra: string) => [base, extra.replace(/^\/+|\/+$/g, '')].filter(Boolean).join('/')
const names = (audience: Pick<Audience, 'everyone' | 'readers'>) => audience.everyone ? 'Everyone in the company' : audience.readers.join(', ') || 'Nobody'

export default function Upload({ folders, stale = false }: { folders: Folder[], stale?: boolean }) {
  const cache = useQueryClient()
  const username = cache.getQueryData<Identity>(sessionKey)?.username
  const files = useQuery({ queryKey: ['files', username], queryFn: async () => await api(cache, '/api/files') as Entry[], retry: false })
  const options = useMemo(() => [...new Set([...folders.map(x => x.folder), ...(files.data ?? []).map(x => x.folder)])].sort(), [folders, files.data])
  const recent = useMemo(() => [...folders].sort((a, b) => {
    const first = a.last_added_at ?? ''
    const second = b.last_added_at ?? ''
    // The API sends UTC ISO timestamps, including fractional seconds when present.
    if (first !== second) return first < second ? 1 : -1
    return a.folder.localeCompare(b.folder)
  }), [folders])
  // Fixed at the start: the newest folder changes when files are deleted, and the view must not jump with it.
  const [selected, setSelected] = useState(() => recent[0]?.folder ?? '')
  const folder = recent.find(item => item.folder === selected) ?? recent[0]
  const [view, setView] = useState<'list' | 'grid'>('list')
  const [showForm, setShowForm] = useState(false)
  const [target, setTarget] = useState(folder.folder)
  const [queue, setQueue] = useState<Row[]>([])
  const [picks, setPicks] = useState(0)
  const [audiences, setAudiences] = useState<Record<string, Audience>>({})
  const [checks, setChecks] = useState<Record<string, boolean>>({})
  const [running, setRunning] = useState(false)
  const [position, setPosition] = useState(0)
  const [finished, setFinished] = useState(false)
  const stop = useRef(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const folderInput = useRef<HTMLInputElement>(null)
  const actionTrigger = useRef<HTMLElement>(null)
  const [actionError, setActionError] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [action, setAction] = useState<{ kind: FileAction, file: Entry } | null>(null)
  const [replacement, setReplacement] = useState<File | null>(null)
  const [destination, setDestination] = useState('')
  const [moveSub, setMoveSub] = useState('')
  const [actionAudience, setActionAudience] = useState<Audience | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const directorySupported = 'webkitdirectory' in document.createElement('input')
  const refresh = () => Promise.all([
    cache.invalidateQueries({ queryKey: ['files'] }),
    cache.invalidateQueries({ queryKey: ['upload', 'folders'] }),
  ])
  const paths = useMemo(() => [...new Set(queue.filter(row => row.state === 'Waiting').map(row => row.folder))], [queue])
  useEffect(() => {
    let active = true
    // The server answers only for folders you may add to (403 otherwise, D82): those rows say you can't add there.
    const denied: Audience = { can_add: false, everyone: false, readers: [], rule_folder: null, override: false, usernames: [] }
    const audienceOf = (folder: string) => api(cache, '/api/upload/audience', 'GET', { folder }).catch((e: unknown) => {
      if (e instanceof ApiError && e.status === 403) return denied
      throw e
    })
    Promise.all(paths.map(async folder => [folder, await audienceOf(folder)] as const)).then(results => {
      if (active) setAudiences(Object.fromEntries(results))
    }).catch(e => { if (active) setError(detail(e)) })
    return () => { active = false }
  }, [cache, paths.join('\n'), picks])
  useEffect(() => {
    setActionAudience(null); setConfirmed(false)
    if (!action || action.kind === 'delete') return
    const folder = action.kind === 'replace' ? action.file.folder : join(destination, moveSub)
    if (!folder) return
    let active = true
    api(cache, '/api/upload/audience', 'GET', { folder, file_id: action.file.file_id }).then(value => { if (active) setActionAudience(value) }).catch(e => { if (active) setActionError(detail(e)) })
    return () => { active = false }
  }, [cache, action, destination, moveSub])
  // New files join the ones still waiting; finished rows make room for them.
  function pick(list: FileList | File[], into = target) {
    if (running) return
    const added = Array.from(list, file => {
      const parts = (file.webkitRelativePath || '').split('/'); parts.pop()
      const folder = join(into, parts.join('/'))
      return { file, folder, state: /\.pdf$/i.test(file.name) ? 'Waiting' : 'Not a PDF, not uploaded' }
    })
    const again = (row: Row) => added.some(item => item.folder === row.folder && item.file.name === row.file.name)
    setQueue(current => [...current.filter(row => row.state !== 'Ready' && !again(row)), ...added])
    // Ask again who can see each folder, but keep the last answer: clearing it here left Save off for good.
    setPicks(count => count + 1)
    setChecks({}); setError(''); setFinished(false)
  }
  // Files may be dropped anywhere in the window, the side menu included. Without this the browser would
  // leave the app and open the file. Dragged text is left alone.
  const drop = useRef<(files: FileList) => void>(() => {})
  useEffect(() => { drop.current = files => {
    if (document.querySelector('[role="dialog"]')) return
    const into = showForm ? target : folder.folder
    if (!showForm) { setTarget(into); setShowForm(true) }
    if (running) setNotice('Files are still being saved. Add more when this is done.')
    else pick(files, into)
  } })
  useEffect(() => {
    // A file field, as in the Replace dialog, takes dropped files itself.
    const field = (event: DragEvent) => event.target instanceof HTMLInputElement && event.target.type === 'file'
    const over = (event: DragEvent) => { if (!field(event) && event.dataTransfer?.types?.includes('Files')) event.preventDefault() }
    const dropped = (event: DragEvent) => {
      if (field(event) || !event.dataTransfer?.files.length) return
      event.preventDefault()
      drop.current(event.dataTransfer.files)
    }
    window.addEventListener('dragover', over)
    window.addEventListener('drop', dropped)
    return () => { window.removeEventListener('dragover', over); window.removeEventListener('drop', dropped) }
  }, [])
  async function send() {
    setRunning(true); stop.current = false
    const next = [...queue]
    for (let i = 0; i < next.length; i++) {
      if (stop.current) break
      const row = next[i]
      if (row.state !== 'Waiting') continue
      const audience = audiences[row.folder]
      if (!audience?.can_add) { row.state = `You can't add files to ${row.folder}`; setQueue([...next]); continue }
      row.state = 'Uploading'; setPosition(i + 1); setQueue([...next])
      const form = new FormData(); form.set('folder', row.folder); form.set('file', row.file, row.file.name)
      if (audience.everyone) form.set('confirm_everyone', 'true')
      try {
        const result = await upload(cache, '/api/files', form)
        row.state = result.status === 'ready' ? 'Ready' : unreadableMessage(result.reason)
      } catch (e) {
        if (e instanceof ApiError && e.code === 'exists') { row.state = `A file with this name already exists in ${row.folder}`; const current = await cache.fetchQuery({ queryKey: ['files', username], queryFn: async () => await api(cache, '/api/files') as Entry[], staleTime: 0 }).catch(() => [] as Entry[]); row.existing = current.find(f => f.folder === row.folder && f.name === row.file.name)?.file_id }
        else row.state = e instanceof ApiError && e.code === 'confirm_everyone' ? 'Needs the everyone confirmation' : detail(e)
      }
      setQueue([...next]); await refresh()
    }
    setRunning(false); setFinished(true); setNotice('')
  }
  async function perform() {
    if (!action) return
    setActionError('')
    try {
      if (action.kind === 'delete') await api(cache, '/api/files/{file_id}', 'DELETE', { file_id: action.file.file_id })
      if (action.kind === 'move') await api(cache, '/api/files/{file_id}/move', 'POST', { file_id: action.file.file_id }, { folder: join(destination, moveSub), confirm_everyone: !!actionAudience?.everyone && confirmed })
      if (action.kind === 'replace' && replacement) {
        const form = new FormData()
        form.set('file', replacement, replacement.name)
        const result = await upload(cache, '/api/files/{file_id}/replace', form, action.file.file_id)
        if (result.status !== 'ready') {
          setActionError(unreadableMessage(result.reason))
          setReplacement(null)
          await refresh()
          return
        }
      }
      await refresh(); setAction(null); setReplacement(null)
    } catch (e) { setActionError(detail(e)) }
  }
  function open(kind: FileAction, file: Entry, trigger: HTMLElement) { actionTrigger.current = trigger; setAction({ kind, file }); setDestination(options.find(x => x !== file.folder) ?? ''); setMoveSub(''); setReplacement(null); setActionError('') }
  const ready = queue.filter(x => x.state === 'Ready').length
  const unreadable = queue.filter(x => x.state.startsWith('Saved but unreadable')).length
  const targetFolder = folders.find(item => item.folder === target)
  const folderImage = !targetFolder?.total_files ? slateFolder : targetFolder.everyone ? amberFolder : targetFolder.personal_owner ? navyFolder : tealFolder
  const selectStyle = 'h-11 w-full min-w-0 rounded-lg border border-input bg-transparent px-2.5 text-base md:text-sm'
  if (files.isPending) return <UploadLoading />
  if (files.isError && !files.data) return <UploadLoadError retry={() => { void files.refetch() }} />
  return <section className="min-w-0 space-y-4">
    {error && <Alert variant="destructive" className="min-w-0 [overflow-wrap:anywhere]"><AlertDescription>{error} <Button variant="outline" className="min-h-11" onClick={() => { setError(''); setPicks(count => count + 1) }}>Try again</Button></AlertDescription></Alert>}
    {notice && running && <p role="status" className="text-sm text-warning-foreground">{notice}</p>}
    {(files.isError || stale) && <Alert variant="destructive"><AlertDescription>The file list couldn't be refreshed. <Button variant="outline" className="min-h-11" onClick={() => { void refresh() }}>Refresh</Button></AlertDescription></Alert>}
    {showForm ? <>
    <Button variant="outline" onClick={() => {
      // Show the folder just uploaded to. Never while a save runs: the open folder must not change later on its own.
      if (ready && folders.some(item => item.folder === target)) setSelected(target)
      setShowForm(false)
    }}><ArrowLeft aria-hidden="true" /> Back to files</Button>
    <header className="space-y-1 [overflow-wrap:anywhere]">
      <h1 className="text-2xl font-semibold">Upload to <span className="font-mono">{target}</span></h1>
      <p className="text-sm text-subtle-foreground">Check who will see the files, then save.</p>
    </header>
    <div className="grid min-w-0 gap-4 lg:grid-cols-2">
      <div className="min-w-0 space-y-4 self-start rounded-[14px] border border-border bg-card p-4 shadow-card">
        <div className="space-y-3 rounded-[20px] border-2 border-dashed border-input bg-muted p-4 text-center">
          <img src={folderImage} alt="" className="mx-auto h-24 max-w-full object-contain" />
          <p className="font-semibold">Drop one or more PDFs here</p>
          <p className="text-sm text-subtle-foreground">PDF only, up to 25 MB each. Scanned PDFs aren't supported yet.</p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button variant="outline" className="min-h-11" disabled={running} onClick={() => fileInput.current?.click()}>Choose files</Button>
            <input ref={fileInput} className="sr-only" type="file" accept=".pdf" multiple aria-label="Choose files" onChange={e => { if (e.currentTarget.files) pick(e.currentTarget.files); e.currentTarget.value = '' }} />
            {directorySupported && <><Button variant="outline" className="min-h-11" disabled={running} onClick={() => folderInput.current?.click()}>Choose folder</Button><input ref={folderInput} className="sr-only" type="file" multiple aria-label="Choose folder" {...{ webkitdirectory: '' }} onChange={e => { if (e.currentTarget.files) pick(e.currentTarget.files); e.currentTarget.value = '' }} /></>}
          </div>
        </div>
        <div className="min-w-0 space-y-2"><Label htmlFor="upload-target">Target folder</Label><select id="upload-target" className={selectStyle} value={target} onChange={e => setTarget(e.target.value)}>{options.map(x => <option key={x}>{x}</option>)}</select></div>
        <p className="text-sm text-subtle-foreground">Need a new one? Use New folder.</p>
      </div>
      <div className="min-w-0 space-y-4">
        {paths.map(folder => <div key={folder} className="min-w-0 [overflow-wrap:anywhere]">{audiences[folder] && <div className={'flex gap-2 rounded-[14px] border p-4 text-sm ' + (audiences[folder].everyone ? 'border-warning-foreground bg-warning-soft text-warning-foreground' : 'border-info bg-muted text-foreground')}>
          {audiences[folder].everyone ? <Globe aria-hidden="true" className="size-5 shrink-0" /> : <Info aria-hidden="true" className="size-5 shrink-0 text-info" />}
          <div className="min-w-0">{audiences[folder].can_add ? <p>Who will see files in {folder}: {names(audiences[folder])}</p> : <p>You can't add files to {folder}</p>}{audiences[folder].everyone && <Label className="min-h-11 min-w-0 items-center leading-normal [overflow-wrap:anywhere]"><input type="checkbox" className="shrink-0" checked={!!checks[folder]} onChange={e => setChecks({ ...checks, [folder]: e.target.checked })} /> I understand everyone in the company can read files in {folder}</Label>}</div>
        </div>}</div>)}
        <div className="min-w-0 space-y-4 rounded-[14px] border border-border bg-card p-4 shadow-card">
          <h2 className="font-semibold">{queue.length} {queue.length === 1 ? 'file' : 'files'} chosen</h2>
          {running && <p className="min-w-0 [overflow-wrap:anywhere]">File {position} of {queue.length}: {queue[position - 1]?.file.name}</p>}
          <ul className="min-w-0 space-y-2">{queue.map((row, i) => {
            const state = row.state === 'Waiting' && audiences[row.folder] && !audiences[row.folder].can_add ? "You can't add files to " + row.folder : row.state
            const colour = state === 'Ready' ? 'text-success' : state === 'Waiting' || state === 'Uploading' ? 'text-muted-foreground' : state.startsWith('Saved but unreadable') ? 'text-warning-foreground' : 'text-destructive'
            const Icon = state === 'Ready' ? Check : state === 'Uploading' ? UploadIcon : state.startsWith('A file with this name') ? TriangleAlert : state === 'Waiting' ? FileText : X
            const size = row.file.size < 1024 ? row.file.size + ' B' : row.file.size < 1024 ** 2 ? Math.round(row.file.size / 1024) + ' KB' : Number((row.file.size / 1024 ** 2).toFixed(1)) + ' MB'
            return <li key={i} className="min-w-0 rounded-lg border p-3 [overflow-wrap:anywhere]">
              <div className="flex min-w-0 items-start gap-3">
                <span className={'grid size-9 shrink-0 place-items-center rounded-lg bg-muted ' + colour}><Icon aria-hidden="true" className="size-5" /></span>
                <div className="min-w-0 flex-1"><p className="font-medium">{row.file.name}</p><p className="text-sm text-subtle-foreground">{size} · <span className="font-mono">{row.folder}</span></p><div className={'text-sm ' + colour}>{state}{state === 'Uploading' && ' — File ' + position + ' of ' + queue.length} {row.existing && <Button variant="outline" className="min-h-11" onClick={e => { const file = files.data?.find(f => f.file_id === row.existing); if (file) open('replace', file, e.currentTarget) }}>Replace</Button>}</div></div>
                {!running && row.state !== 'Ready' && <Button variant="ghost" size="icon" className="size-11 shrink-0" aria-label={'Remove ' + row.file.name + ' from the list'} onClick={() => setQueue(current => current.filter(item => item !== row))}><X aria-hidden="true" /></Button>}
              </div>
              {state === 'Uploading' && <div role="progressbar" aria-label={'Uploading ' + row.file.name} className="mt-2 h-1 overflow-hidden rounded-full bg-muted"><div className="h-full w-1/2 animate-pulse bg-primary motion-reduce:animate-none" /></div>}
            </li>
          })}</ul>
          {running ? <Button variant="outline" className="min-h-11" onClick={() => { stop.current = true }}>Stop after this file</Button> : <Button className="min-h-11" disabled={!paths.length || paths.some(p => !audiences[p] || (audiences[p].everyone && !checks[p]))} onClick={send}>Save</Button>}
          {!running && queue.length > 0 && (finished || !queue.some(row => row.state === 'Waiting')) && <p>{ready} ready, {unreadable} unreadable, {queue.length - ready - unreadable} not uploaded</p>}
        </div>
      </div>
    </div>
    </> : <UploadBrowse
      folders={recent}
      folder={folder}
      allFiles={files.data ?? []}
      loading={files.isPending}
      readers={names(folder)}
      selectFolder={setSelected}
      view={view}
      setView={setView}
      openAction={open}
      openUpload={() => {
        setTarget(folder.folder)
        setShowForm(true)
      }}
    />}
      <Dialog.Root open={!!action} onOpenChange={open => { if (!open) setAction(null) }}>
      {action && <Dialog.Portal><Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" /><Dialog.Popup aria-label={`${action.kind} ${action.file.name}`} finalFocus={actionTrigger} initialFocus className="fixed bottom-3 left-1/2 z-50 max-h-[calc(100dvh-1.5rem)] w-[calc(100%-1.5rem)] max-w-lg min-w-0 -translate-x-1/2 md:bottom-auto md:top-1/2 md:-translate-y-1/2 space-y-3 overflow-y-auto rounded-lg border bg-card p-4 shadow-lg [overflow-wrap:anywhere]"><Dialog.Title className="font-semibold">{action.kind} {action.file.name}</Dialog.Title>
        {actionError && <Alert variant="destructive"><AlertDescription>{actionError}</AlertDescription></Alert>}
        {action.kind === 'replace' && <Input aria-label="Replacement PDF" type="file" accept=".pdf" className="h-11" onChange={e => {
          setReplacement(e.currentTarget.files?.[0] ?? null)
          e.currentTarget.value = ''
        }} />}
        {action.kind === 'replace' && replacement && <p>
          {replacement.name === action.file.name ? 'Name stays: ' : 'New name: '}{replacement.name}
        </p>}
        {action.kind === 'move' && <><div className="min-w-0 space-y-2"><Label htmlFor="move-target">Target folder</Label><select id="move-target" className={selectStyle} value={destination} onChange={e => setDestination(e.target.value)}>{options.filter(x => x !== action.file.folder).map(x => <option key={x}>{x}</option>)}</select></div><div className="min-w-0 space-y-2"><Label htmlFor="move-subfolder">New subfolder</Label><Input id="move-subfolder" className="h-11" value={moveSub} onChange={e => setMoveSub(e.target.value)} /></div></>}
        {action.kind === 'delete' ? <p>Delete {action.file.name}?</p> : actionAudience && <><p>{actionAudience.override && action.kind === 'move' ? 'Access is set by admin for this file. It stays: ' : 'Who can see it: '}{names(actionAudience)}</p>{action.kind === 'move' && actionAudience.everyone && <Alert><Label className="min-h-11 min-w-0 items-center leading-normal [overflow-wrap:anywhere]"><input type="checkbox" className="shrink-0" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I understand everyone in the company can read files in {join(destination, moveSub)}</Label></Alert>}</>}
        <div className="flex flex-wrap gap-2"><Button variant={action.kind === 'delete' ? 'destructive' : 'default'} className="min-h-11" disabled={action.kind !== 'delete' && (!actionAudience || !actionAudience.can_add || (action.kind === 'replace' && !replacement) || (action.kind === 'move' && actionAudience.everyone && !confirmed))} onClick={perform}>Confirm {action.kind}</Button><Dialog.Close render={<Button variant="outline" className="min-h-11" />}>Cancel</Dialog.Close></div>
      </Dialog.Popup></Dialog.Portal>}
      </Dialog.Root>
  </section>
}
