import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError, sessionKey, upload, type Identity } from './api/client'
import { Dialog } from '@base-ui/react/dialog'
import { Button } from './components/ui/button'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import { Alert, AlertDescription } from './components/ui/alert'
import { Card, CardContent, CardHeader, CardTitle } from './components/ui/card'

type Folder = components['schemas']['UploadFolder']
type Entry = components['schemas']['FileEntry']
type Audience = components['schemas']['UploadAudience']
type Row = { file: File, folder: string, state: string, existing?: number }
const detail = (error: unknown) => error instanceof ApiError ? error.detail : 'Request failed'
const join = (base: string, extra: string) => [base, extra.replace(/^\/+|\/+$/g, '')].filter(Boolean).join('/')
const names = (audience: Audience) => audience.everyone ? 'Everyone in the company' : audience.readers.join(', ') || 'Nobody'

export default function Upload({ folders }: { folders: Folder[] }) {
  const cache = useQueryClient()
  const username = cache.getQueryData<Identity>(sessionKey)?.username
  const files = useQuery({ queryKey: ['files', username], queryFn: async () => await api(cache, '/api/files') as Entry[], retry: false })
  const options = useMemo(() => [...new Set([...folders.map(x => x.folder), ...(files.data ?? []).map(x => x.folder)])].sort(), [folders, files.data])
  const [target, setTarget] = useState(folders[0].folder)
  const [sub, setSub] = useState('')
  const [queue, setQueue] = useState<Row[]>([])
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
  const [action, setAction] = useState<{ kind: 'replace' | 'move' | 'delete', file: Entry } | null>(null)
  const [replacement, setReplacement] = useState<File | null>(null)
  const [destination, setDestination] = useState('')
  const [moveSub, setMoveSub] = useState('')
  const [actionAudience, setActionAudience] = useState<Audience | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const directorySupported = 'webkitdirectory' in document.createElement('input')
  const refresh = () => cache.invalidateQueries({ queryKey: ['files'] })
  const paths = useMemo(() => [...new Set(queue.filter(row => row.state === 'Waiting').map(row => row.folder))], [queue])
  useEffect(() => {
    let active = true
    Promise.all(paths.map(async folder => [folder, await api(cache, '/api/upload/audience', 'GET', { folder })] as const)).then(results => {
      if (active) setAudiences(Object.fromEntries(results))
    }).catch(e => { if (active) setError(detail(e)) })
    return () => { active = false }
  }, [cache, paths.join('\n')])
  useEffect(() => {
    setActionAudience(null); setConfirmed(false)
    if (!action || action.kind === 'delete') return
    const folder = action.kind === 'replace' ? action.file.folder : join(destination, moveSub)
    if (!folder) return
    let active = true
    api(cache, '/api/upload/audience', 'GET', { folder, file_id: action.file.file_id }).then(value => { if (active) setActionAudience(value) }).catch(e => { if (active) setActionError(detail(e)) })
    return () => { active = false }
  }, [cache, action, destination, moveSub])
  function pick(input: HTMLInputElement) {
    const list = input.files
    if (!list) return
    const base = join(target, sub)
    setQueue(Array.from(list, file => {
      const parts = (file.webkitRelativePath || '').split('/'); parts.pop()
      const folder = join(base, parts.join('/'))
      return { file, folder, state: /\.pdf$/i.test(file.name) ? 'Waiting' : 'Not a PDF, not uploaded' }
    }))
    input.value = ''
    setAudiences({}); setChecks({}); setError(''); setFinished(false)
  }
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
        row.state = result.status === 'ready' ? 'Ready' : `Saved but unreadable: ${result.reason}. Replace it with a readable PDF (scanned PDFs aren't supported yet)`
      } catch (e) {
        if (e instanceof ApiError && e.code === 'exists') { row.state = `A file with this name already exists in ${row.folder}`; const current = await cache.fetchQuery({ queryKey: ['files', username], queryFn: async () => await api(cache, '/api/files') as Entry[], staleTime: 0 }).catch(() => [] as Entry[]); row.existing = current.find(f => f.folder === row.folder && f.name === row.file.name)?.file_id }
        else row.state = e instanceof ApiError && e.code === 'confirm_everyone' ? 'Needs the everyone confirmation' : detail(e)
      }
      setQueue([...next]); await refresh()
    }
    setRunning(false); setFinished(true)
  }
  async function perform() {
    if (!action) return
    setActionError('')
    try {
      if (action.kind === 'delete') await api(cache, '/api/files/{file_id}', 'DELETE', { file_id: action.file.file_id })
      if (action.kind === 'move') await api(cache, '/api/files/{file_id}/move', 'POST', { file_id: action.file.file_id }, { folder: join(destination, moveSub), confirm_everyone: !!actionAudience?.everyone && confirmed })
      if (action.kind === 'replace' && replacement) { const form = new FormData(); form.set('file', replacement, replacement.name); await upload(cache, '/api/files/{file_id}/replace', form, action.file.file_id) }
      await refresh(); setAction(null); setReplacement(null)
    } catch (e) { setActionError(detail(e)) }
  }
  function open(kind: 'replace' | 'move' | 'delete', file: Entry, trigger: HTMLElement) { actionTrigger.current = trigger; setAction({ kind, file }); setDestination(options.find(x => x !== file.folder) ?? ''); setMoveSub(''); setReplacement(null); setActionError('') }
  const ready = queue.filter(x => x.state === 'Ready').length
  const unreadable = queue.filter(x => x.state.startsWith('Saved but unreadable')).length
  const selectStyle = 'h-11 w-full min-w-0 rounded-lg border border-input bg-transparent px-2.5 text-base md:text-sm'
  return <section className="min-w-0 space-y-4">
    {error && <Alert variant="destructive" className="min-w-0 [overflow-wrap:anywhere]"><AlertDescription>{error}</AlertDescription></Alert>}
    <Card className="min-w-0"><CardHeader><CardTitle><h1 className="text-2xl font-semibold">Upload files</h1></CardTitle></CardHeader>
      <CardContent className="min-w-0 space-y-4">
        <div className="grid min-w-0 gap-4 sm:grid-cols-2">
          <div className="min-w-0 space-y-2"><Label htmlFor="upload-target">Target folder</Label><select id="upload-target" className={selectStyle} value={target} onChange={e => setTarget(e.target.value)}>{options.map(x => <option key={x}>{x}</option>)}</select></div>
          <div className="min-w-0 space-y-2"><Label htmlFor="upload-subfolder">New subfolder</Label><Input id="upload-subfolder" className="h-11" value={sub} onChange={e => setSub(e.target.value)} /></div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" className="min-h-11" onClick={() => fileInput.current?.click()}>Choose files</Button>
          <input ref={fileInput} className="sr-only" type="file" accept=".pdf" multiple aria-label="Choose files" onChange={e => pick(e.currentTarget)} />
          {directorySupported && <><Button variant="outline" className="min-h-11" onClick={() => folderInput.current?.click()}>Choose folder</Button><input ref={folderInput} className="sr-only" type="file" multiple aria-label="Choose folder" {...{ webkitdirectory: '' }} onChange={e => pick(e.currentTarget)} /></>}
          <span className="text-sm text-muted-foreground">{queue.length} {queue.length === 1 ? 'file' : 'files'} chosen</span>
        </div>
        {paths.map(folder => <div key={folder} className="min-w-0 space-y-2 [overflow-wrap:anywhere]">{audiences[folder] && <><p>Who will see files in {folder}: {names(audiences[folder])}</p>{!audiences[folder].can_add && <p>You can't add files to {folder}</p>}{audiences[folder].everyone && <Alert><Label className="min-h-11 min-w-0 items-center leading-normal [overflow-wrap:anywhere]"><input type="checkbox" className="shrink-0" checked={!!checks[folder]} onChange={e => setChecks({ ...checks, [folder]: e.target.checked })} /> I understand everyone in the company can read files in {folder}</Label></Alert>}</>}</div>)}
        <ul className="min-w-0 space-y-2">{queue.map((row, i) => {
          const state = row.state === 'Waiting' && audiences[row.folder] && !audiences[row.folder].can_add ? `You can't add files to ${row.folder}` : row.state
          const colour = state === 'Ready' ? 'text-green-700' : state === 'Waiting' || state === 'Uploading' ? 'text-muted-foreground' : state.startsWith('Saved but unreadable') ? 'text-amber-700' : 'text-red-700'
          return <li key={i} className="min-w-0 rounded-lg border p-3 [overflow-wrap:anywhere]"><p className="min-w-0 font-medium">{row.file.name}</p><p className="min-w-0 text-sm text-muted-foreground">{row.folder}</p><div className={`min-w-0 text-sm ${colour}`}>{state}{state === 'Uploading' && ` — File ${position} of ${queue.length}`} {row.existing && <Button variant="outline" className="min-h-11" onClick={e => { const file = files.data?.find(f => f.file_id === row.existing); if (file) open('replace', file, e.currentTarget) }}>Replace</Button>}</div></li>
        })}</ul>
        {running && <p className="min-w-0 [overflow-wrap:anywhere]">File {position} of {queue.length}: {queue[position - 1]?.file.name}</p>}
        {running ? <Button variant="outline" className="min-h-11" onClick={() => { stop.current = true }}>Stop after this file</Button> : <Button className="min-h-11" disabled={!paths.length || paths.some(p => !audiences[p] || (audiences[p].everyone && !checks[p]))} onClick={send}>Save</Button>}
        {!running && queue.length > 0 && (finished || !queue.some(row => row.state === 'Waiting')) && <p>{ready} ready, {unreadable} unreadable, {queue.length - ready - unreadable} not uploaded</p>}
      </CardContent>
    </Card>
    <Card className="min-w-0"><CardHeader><CardTitle><h2 className="text-xl font-semibold">My files</h2></CardTitle></CardHeader><CardContent className="min-w-0 space-y-4">
      {options.map(folder => { const rows = (files.data ?? []).filter(x => x.folder === folder); return rows.length ? <div key={folder} className="min-w-0 space-y-2"><h3 className="min-w-0 font-semibold [overflow-wrap:anywhere]">{folder}</h3>{rows.map(file => <div key={file.file_id} className={`min-w-0 space-y-2 rounded-lg border p-3 [overflow-wrap:anywhere] ${file.status !== 'ready' ? 'border-red-500' : ''}`}>
        <div className="min-w-0"><p className="font-medium">{file.name}</p><p className="text-sm">{file.status === 'ready' ? 'Ready' : file.status === 'pending' ? 'Still processing' : file.status === 'unreadable' ? `Unreadable: ${file.reason}` : file.status === 'missing' ? 'Missing from the store. Replace it to restore it.' : 'Changed outside Rightview. Replace it to restore it.'}</p>{file.has_override && <span className="inline-block rounded bg-neutral-100 px-2 py-1 text-xs text-muted-foreground">Access set by admin</span>}</div>
        <div className="flex flex-wrap gap-2">{(['replace', 'move', 'delete'] as const).map(kind => <Button variant={kind === 'delete' ? 'destructive' : 'outline'} className="min-h-11" key={kind} onClick={e => open(kind, file, e.currentTarget)}>{kind[0].toUpperCase() + kind.slice(1)}</Button>)}</div>
      </div>)}</div> : null })}
      <Dialog.Root open={!!action} onOpenChange={open => { if (!open) setAction(null) }}>
      {action && <Dialog.Portal><Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" /><Dialog.Popup aria-label={`${action.kind} ${action.file.name}`} finalFocus={actionTrigger} initialFocus className="fixed left-1/2 top-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg min-w-0 -translate-x-1/2 -translate-y-1/2 space-y-3 overflow-y-auto rounded-lg border bg-card p-4 shadow-lg [overflow-wrap:anywhere]"><Dialog.Title className="font-semibold">{action.kind} {action.file.name}</Dialog.Title>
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
    </CardContent></Card>
  </section>
}
