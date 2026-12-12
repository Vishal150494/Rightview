import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError, sessionKey, upload, type Identity } from './api/client'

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
    api(cache, '/api/upload/audience', 'GET', { folder, file_id: action.file.file_id }).then(value => { if (active) setActionAudience(value) }).catch(e => { if (active) setError(detail(e)) })
    return () => { active = false }
  }, [cache, action, destination, moveSub])
  function pick(list: FileList | null) {
    if (!list) return
    const base = join(target, sub)
    setQueue(Array.from(list, file => {
      const parts = (file.webkitRelativePath || '').split('/'); parts.pop()
      const folder = join(base, parts.join('/'))
      return { file, folder, state: /\.pdf$/i.test(file.name) ? 'Waiting' : 'Not a PDF, not uploaded' }
    }))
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
      const form = new FormData(); form.set('folder', row.folder); form.set('file', row.file)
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
    setError('')
    try {
      if (action.kind === 'delete') await api(cache, '/api/files/{file_id}', 'DELETE', { file_id: action.file.file_id })
      if (action.kind === 'move') await api(cache, '/api/files/{file_id}/move', 'POST', { file_id: action.file.file_id }, { folder: join(destination, moveSub), confirm_everyone: !!actionAudience?.everyone && confirmed })
      if (action.kind === 'replace' && replacement) { const form = new FormData(); form.set('file', replacement); await upload(cache, '/api/files/{file_id}/replace', form, action.file.file_id) }
      await refresh(); setAction(null); setReplacement(null)
    } catch (e) { setError(detail(e)) }
  }
  function open(kind: 'replace' | 'move' | 'delete', file: Entry) { setAction({ kind, file }); setDestination(options.find(x => x !== file.folder) ?? ''); setMoveSub(''); setReplacement(null); setError('') }
  const ready = queue.filter(x => x.state === 'Ready').length
  const unreadable = queue.filter(x => x.state.startsWith('Saved but unreadable')).length
  return <section className="space-y-4"><h1 className="text-2xl font-semibold">Upload files</h1>
    {error && <p role="alert">{error}</p>}
    <label>Target folder <select value={target} onChange={e => setTarget(e.target.value)}>{options.map(x => <option key={x}>{x}</option>)}</select></label>
    <label> New subfolder <input value={sub} onChange={e => setSub(e.target.value)} /></label>
    <div><label>Choose files <input type="file" accept=".pdf" multiple aria-label="Choose files" onChange={e => pick(e.target.files)} /></label></div>
    {directorySupported && <div><label>Choose folder <input type="file" multiple {...{ webkitdirectory: '' }} onChange={e => pick(e.target.files)} /></label></div>}
    {paths.map(folder => <div key={folder}>{audiences[folder] && <><p>Who will see files in {folder}: {names(audiences[folder])}</p>{!audiences[folder].can_add && <p>You can't add files to {folder}</p>}{audiences[folder].everyone && <label><input type="checkbox" checked={!!checks[folder]} onChange={e => setChecks({ ...checks, [folder]: e.target.checked })} /> I understand everyone in the company can read files in {folder}</label>}</>}</div>)}
    <ul>{queue.map((row, i) => <li key={i}>{row.file.name} — {row.folder} — {row.state === 'Waiting' && audiences[row.folder] && !audiences[row.folder].can_add ? `You can't add files to ${row.folder}` : row.state} {row.existing && <button onClick={() => { const file = files.data?.find(f => f.file_id === row.existing); if (file) open('replace', file) }}>Replace</button>}</li>)}</ul>
    {running && <p>File {position} of {queue.length}: {queue[position - 1]?.file.name}</p>}
    {running ? <button onClick={() => { stop.current = true }}>Stop after this file</button> : <button disabled={!paths.length || paths.some(p => !audiences[p] || (audiences[p].everyone && !checks[p]))} onClick={send}>Save</button>}
    {!running && queue.length > 0 && (finished || !queue.some(row => row.state === 'Waiting')) && <p>{ready} ready, {unreadable} unreadable, {queue.length - ready - unreadable} not uploaded</p>}
    <h2 className="text-xl font-semibold">My files</h2>
    {options.map(folder => { const rows = (files.data ?? []).filter(x => x.folder === folder); return rows.length ? <div key={folder}><h3>{folder}</h3>{rows.map(file => <div key={file.file_id} className={file.status !== 'ready' ? 'border border-red-500 p-2' : 'p-2'}>{file.name} — {file.status === 'ready' ? 'Ready' : file.status === 'pending' ? 'Still processing' : file.status === 'unreadable' ? `Unreadable: ${file.reason}` : file.status === 'missing' ? 'Missing from the store. Replace it to restore it.' : 'Changed outside Rightview. Replace it to restore it.'} {file.has_override && <span>Access set by admin</span>} {(['replace', 'move', 'delete'] as const).map(kind => <button className="min-h-11 min-w-11 px-2" key={kind} onClick={() => open(kind, file)}>{kind[0].toUpperCase() + kind.slice(1)}</button>)}</div>)}</div> : null })}
    {action && <div role="dialog" aria-label={`${action.kind} ${action.file.name}`} className="border p-4 space-y-2"><h2>{action.kind} {action.file.name}</h2>
      {action.kind === 'replace' && <input aria-label="Replacement PDF" type="file" accept=".pdf" onChange={e => setReplacement(e.target.files?.[0] ?? null)} />}
      {action.kind === 'move' && <><label>Target folder <select value={destination} onChange={e => setDestination(e.target.value)}>{options.filter(x => x !== action.file.folder).map(x => <option key={x}>{x}</option>)}</select></label><label> New subfolder <input value={moveSub} onChange={e => setMoveSub(e.target.value)} /></label></>}
      {action.kind === 'delete' ? <p>Delete {action.file.name}?</p> : actionAudience && <><p>{actionAudience.override && action.kind === 'move' ? 'Access is set by admin for this file. It stays: ' : 'Who can see it: '}{names(actionAudience)}</p>{action.kind === 'move' && actionAudience.everyone && <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I understand everyone in the company can read files in {join(destination, moveSub)}</label>}</>}
      <button className={action.kind === 'delete' ? 'min-h-11 bg-red-700 px-2 text-white' : 'min-h-11 px-2'} disabled={action.kind !== 'delete' && (!actionAudience || !actionAudience.can_add || (action.kind === 'replace' && !replacement) || (action.kind === 'move' && actionAudience.everyone && !confirmed))} onClick={perform}>Confirm {action.kind}</button><button className="min-h-11 px-2" onClick={() => setAction(null)}>Cancel</button>
    </div>}
  </section>
}
