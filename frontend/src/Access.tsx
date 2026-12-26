import { Fragment, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError } from './api/client'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'
import { Folder, RotateCw } from 'lucide-react'
import { DeleteFolder, EditFolderAccess } from './FolderAccess'
import { AccessMap } from './AccessMap'

type AccessMap = components['schemas']['AccessMap']
type AccessFile = components['schemas']['AccessFile']
type AccessFolder = components['schemas']['AccessFolder']
type FileRef = Pick<AccessFile, 'file_id' | 'folder' | 'name'>
type FolderNode = { path: string, name: string, folder?: AccessFolder, children: FolderNode[] }

function plain(grant: string) {
  return grant === 'everyone' ? 'Everyone' : grant.replace(/^(role|user):/, '')
}

function grants(values: string[]) { return values.map(plain).join(', ') || 'Nobody' }

function folderTree(folders: AccessFolder[]) {
  const roots: FolderNode[] = []
  const byPath = new Map<string, FolderNode>()
  for (const folder of folders) {
    let parent: FolderNode | undefined
    let path = ''
    for (const name of folder.folder.split('/').filter(Boolean)) {
      path = path ? `${path}/${name}` : name
      let node = byPath.get(path)
      if (!node) {
        node = { path, name, children: [] }
        byPath.set(path, node)
        if (parent) parent.children.push(node)
        else roots.push(node)
      }
      parent = node
    }
    if (parent) parent.folder = folder
  }
  return roots
}

// Long lists scroll inside their own box so the rest of the page stays in reach.
const scrollBox = 'max-h-[min(50svh,520px)] min-w-0'

function message(error: unknown) {
  return error instanceof ApiError ? error.detail : 'Request failed'
}

function RemoveAction({ file, onRemoved, refresh }: {
  file: FileRef, onRemoved: (id: number) => void, refresh: () => Promise<void>
}) {
  const cache = useQueryClient()
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function remove() {
    setBusy(true)
    setError('')
    try {
      await api(cache, '/api/admin/files/{file_id}', 'DELETE', { file_id: file.file_id })
      onRemoved(file.file_id)
      setConfirm(false)
      await refresh()
    } catch (failure) {
      setError(failure instanceof ApiError && failure.status === 404 ? 'File not found' : message(failure))
      if (failure instanceof ApiError && failure.status === 404) await refresh()
    } finally {
      setBusy(false)
    }
  }

  return <div className="space-y-2">
    {!confirm ? <Button variant="outline" className="text-destructive" disabled={busy} onClick={() => setConfirm(true)}>Remove file</Button> : <>
      <p className="text-sm text-red-700 [overflow-wrap:anywhere]">
        Remove {file.name} from {file.folder}? This deletes the stored file and its search index. It can't be undone.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" disabled={busy} onClick={() => setConfirm(false)}>Cancel</Button>
        <Button disabled={busy} onClick={() => void remove()}>Confirm remove file</Button>
      </div>
    </>}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
  </div>
}

function FileDetail({ file, folder, users, refresh, onRemoved }: {
  file: AccessFile, folder: AccessFolder | undefined, users: AccessMap['users'],
  refresh: () => Promise<void>, onRemoved: (id: number) => void,
}) {
  const cache = useQueryClient()
  const [ticks, setTicks] = useState<string[]>(file.override ?? [])
  const [busy, setBusy] = useState(false)
  const [confirmHide, setConfirmHide] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [readersNow, setReadersNow] = useState<string[] | null>(null)
  const choices = [
    'everyone', 'role:Employee', 'role:HR', 'role:Finance', 'role:Management',
    ...users.filter(user => !user.roles.includes('Admin')).map(user => `user:${user.username}`),
  ]

  function toggle(grant: string) {
    setTicks(current => current.includes(grant) ? current.filter(item => item !== grant) : [...current, grant])
  }

  async function change(method: 'PUT' | 'DELETE', grants = ticks) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (method === 'PUT') {
        const result = await api(cache, '/api/admin/files/{file_id}/override', 'PUT', { file_id: file.file_id }, { grants })
        setReadersNow(result.readers)
        setTicks(grants)
        setNotice('Override saved')
      } else {
        const result = await api(cache, '/api/admin/files/{file_id}/override', 'DELETE', { file_id: file.file_id })
        setReadersNow(result.readers)
        setTicks([])
        setNotice('Override removed')
      }
      setConfirmHide(false)
      await refresh()
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(false)
    }
  }

  return <section aria-label="File detail" className="min-w-0 space-y-4 rounded-[14px] border bg-card p-4 shadow-card [overflow-wrap:anywhere]">
    <h2 className="font-mono text-lg font-semibold">{file.folder}/{file.name}</h2>
    <p className="text-sm">Status: <span className={`inline-flex h-6 items-center rounded-full px-2 text-xs font-medium ${file.status === 'ready' ? 'bg-success-soft text-success' : file.status === 'pending' ? 'bg-warning-soft text-warning-foreground' : 'bg-destructive-soft text-destructive'}`}>{file.status}</span></p>
    <p className="text-sm">Readers: <span>{file.readers.length ? file.readers.join(', ') : 'Nobody'}</span></p>
    <p className="text-sm">{file.override === null
      ? `Folder rule: ${folder?.read_from ?? 'none'}`
      : `Override: ${grants(file.override)}`}</p>
    {readersNow && <p className="text-sm">Readers now: {readersNow.join(', ') || 'Nobody'}</p>}
    <fieldset disabled={busy} className="space-y-3">
      <legend className="font-medium">Override for this file only (optional)</legend>
      <p className="text-sm">Without an override, this file follows the folder rule: {grants(folder?.read_grants ?? [])} can read.</p>
      <div className="grid gap-2 sm:grid-cols-2">
        {choices.map(grant => <label key={grant} className="flex min-h-11 min-w-0 items-center gap-2 text-sm [overflow-wrap:anywhere]">
          <input type="checkbox" checked={ticks.includes(grant)} onChange={() => toggle(grant)} />{plain(grant)}
        </label>)}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy || (!ticks.length && file.override === null)} onClick={() => void change(ticks.length ? 'PUT' : 'DELETE')}>
          {ticks.length ? 'Save override' : 'Use folder rule instead'}
        </Button>
        <Button variant="outline" disabled={busy} onClick={() => setConfirmHide(true)}>Hide from everyone</Button>
      </div>
      {!ticks.length && file.override === null && <p className="text-sm">No override is set</p>}
      {confirmHide && <div className="space-y-2 rounded-lg border border-red-300 p-3 text-sm">
        <p>Nobody will be able to read this file, including its owner.</p>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={busy} onClick={() => setConfirmHide(false)}>Cancel</Button>
          <Button disabled={busy} onClick={() => void change('PUT', [])}>Confirm hide</Button>
        </div>
      </div>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {notice && <p role="status" className="text-sm text-green-700">{notice}</p>}
    </fieldset>
    <RemoveAction file={file} onRemoved={onRemoved} refresh={refresh} />
  </section>
}

function FolderBranch({ node, map, expanded, toggle, select }: {
  node: FolderNode, map: AccessMap, expanded: string[], toggle: (path: string) => void, select: (id: number) => void,
}) {
  const open = expanded.includes(node.path)
  const [editing, setEditing] = useState(false)
  const cache = useQueryClient()
  const folder = node.folder
  const createdBy = folder?.created_by
  const files = map.files.filter(file => file.folder === node.path)
  const below = `${node.path}/`
  const descendants = map.files.filter(file => file.folder === node.path || file.folder.startsWith(below))
  const subfolders = map.folders.filter(item => item.folder.startsWith(below))
  const hasOverride = descendants.some(file => file.override !== null)
  const readers = folder?.readers ?? []
  const audiences = [...descendants, ...subfolders].map(item => item.readers)
  const otherReaders = [...new Set(audiences.flat().filter(name => !readers.includes(name)))].sort()
  const hasClosed = audiences.some(inside => readers.some(name => !inside.includes(name)))
  const hasOtherAdders = subfolders.some(item => item.adders.some(name => !folder?.adders.includes(name)))
  const readFrom = folder?.read_from
  const addFrom = folder?.add_from
  let ruleSource = ''
  if ((readFrom && readFrom !== node.path) || (addFrom && addFrom !== node.path)) {
    ruleSource = readFrom === addFrom ? ` Rule from ${readFrom}.`
      : `${readFrom && readFrom !== node.path ? ` Read rule from ${readFrom}.` : ''}${addFrom && addFrom !== node.path ? ` Add rule from ${addFrom}.` : ''}`
  }

  const pill = 'inline-flex h-6 items-center rounded-full px-2 text-xs font-medium'
  const cell = 'px-[14px] py-3 align-top lg:px-2.5'
  return <Fragment>
    <tr className="border-t">
      <td className={cell}>
        <button type="button" aria-label={`Folder ${node.name}`} aria-expanded={open} onClick={() => toggle(node.path)}
          className="flex min-h-11 items-center gap-2 text-left hover:text-primary focus-visible:outline-2" style={{ paddingLeft: `${(node.path.split('/').length - 1) * 16}px` }}>
          <span aria-hidden="true">{open ? '▾' : '▸'}</span><Folder size={20} strokeWidth={1.75} className="shrink-0" /><span className="font-mono whitespace-nowrap">{node.name}</span>
          <span className="sr-only">{descendants.length} {descendants.length === 1 ? 'file' : 'files'}{hasOverride && ' Override'}</span>
        </button>
      </td>
      <td className={cell}><div className="flex flex-wrap gap-1">{folder?.read_grants.length ? folder.read_grants.map(grant => <span key={grant} className={`${pill} ${grant === 'everyone' ? 'bg-warning-soft text-warning-foreground' : 'bg-secondary text-secondary-foreground'}`}>{plain(grant)}</span>) : <span className={`${pill} bg-muted text-muted-foreground`}>Nobody</span>}
        {(otherReaders.length > 0 || hasClosed) && <span className={`${pill} bg-warning-soft text-warning-foreground`}>Varies inside</span>}
        {createdBy && <span className={`${pill} bg-muted text-foreground`}>Created by {createdBy}</span>}</div></td>
      <td className={`${cell} whitespace-nowrap`}>{descendants.length} {descendants.length === 1 ? 'file' : 'files'}</td>
      <td className={cell}>{hasOverride ? <span className={`${pill} bg-warning-soft text-warning-foreground`}>Override</span> : <span className={`${pill} bg-muted text-muted-foreground`}>None</span>}</td>
    </tr>
    {open && <>
      <tr className="border-t"><td colSpan={4} className={`${cell} space-y-1 text-xs text-muted-foreground [overflow-wrap:anywhere]`}>
        <p>{folder && (readFrom || addFrom)
          ? `Files placed directly in this folder: ${grants(folder.read_grants)} can read. ${grants(folder.add_grants)} can add.${ruleSource}`
          : 'No folder rule: nobody can read or add files here.'}</p>
        {otherReaders.length > 0 && <p>Some files or subfolders inside can also be read by: {otherReaders.join(', ')}.</p>}
        {hasClosed && <p>Some files or subfolders inside are closed to some of these readers.</p>}
        {hasOtherAdders && <p>Other people can add files in some subfolders.</p>}
        {createdBy && <>Created in the app by {createdBy}. <Button variant="outline" className="ml-1" onClick={() => setEditing(true)}>Edit access</Button>
          <EditFolderAccess folder={node.path} open={editing} onOpenChange={setEditing}
            onSaved={() => Promise.all([cache.invalidateQueries({ queryKey: ['admin', 'map'] }), cache.invalidateQueries({ queryKey: ['admin', 'status'] })])} />
          <DeleteFolder folder={node.path} empty={!descendants.length && !node.children.length}
            onDeleted={() => cache.invalidateQueries({ queryKey: ['admin', 'map'] })} /></>}</td></tr>
      {files.map(file => <tr key={file.file_id} className="border-t"><td colSpan={4} className={cell}>
        <button type="button" aria-label={file.name} onClick={() => select(file.file_id)} className="flex min-h-11 items-center gap-2 text-left hover:text-primary focus-visible:outline-2" style={{ paddingLeft: `${node.path.split('/').length * 16}px` }}>
          <span className="font-mono [overflow-wrap:anywhere]">{file.name}</span>
          {file.status !== 'ready' && <span className={`${pill} bg-destructive-soft text-destructive`}>{file.status}</span>}
          {file.override !== null && <span className={`${pill} bg-warning-soft text-warning-foreground`}>Override</span>}
        </button>
      </td></tr>)}
      {node.children.map(child => <FolderBranch key={child.path} node={child} map={map} expanded={expanded} toggle={toggle} select={select} />)}
    </>}
  </Fragment>
}

export default function Access() {
  const cache = useQueryClient()
  const status = useQuery({
    queryKey: ['admin', 'status'], queryFn: () => api(cache, '/api/admin/status'), retry: false,
  })
  const map = useQuery({
    queryKey: ['admin', 'map'], queryFn: () => api(cache, '/api/admin/access-map'),
    enabled: status.data?.rules_valid === true, retry: false,
  })
  const [expanded, setExpanded] = useState<string[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [reloadConfirm, setReloadConfirm] = useState(false)
  const [reloadBusy, setReloadBusy] = useState(false)
  const [report, setReport] = useState<components['schemas']['RulesReport'] | null>(null)
  const [reloadError, setReloadError] = useState('')
  const selected = map.data?.files.find(file => file.file_id === selectedId)

  async function refresh() {
    await Promise.all([
      cache.invalidateQueries({ queryKey: ['admin', 'map'] }),
      cache.invalidateQueries({ queryKey: ['admin', 'status'] }),
    ])
  }

  async function reload() {
    setReloadBusy(true)
    setReloadError('')
    setReport(null)
    try {
      const result = await api(cache, '/api/admin/rules/reload', 'POST')
      setReport(result)
      setReloadConfirm(false)
      await refresh()
    } catch (error) {
      setReloadError(message(error))
    } finally {
      setReloadBusy(false)
    }
  }

  const reloadControl = <div className="space-y-2">
    {!reloadConfirm ? <Button variant="outline" disabled={reloadBusy} onClick={() => setReloadConfirm(true)}><RotateCw size={20} strokeWidth={1.75} />Reload rules</Button> : <>
      <p>Reload the folder rules from the settings file? If the file has an error, nobody can read or add files until it's fixed.</p>
      <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={reloadBusy} onClick={() => setReloadConfirm(false)}>Cancel reload</Button>
        <Button disabled={reloadBusy} onClick={() => void reload()}>Confirm reload</Button></div>
    </>}
  </div>

  function toggle(path: string) {
    setExpanded(current => current.includes(path) ? current.filter(item => item !== path) : [...current, path])
  }

  function selectProblem(file: FileRef) {
    const parts = file.folder.split('/').filter(Boolean)
    setExpanded(current => [...new Set([...current, ...parts.map((_, i) => parts.slice(0, i + 1).join('/'))])])
    setSelectedId(file.file_id)
  }

  function onRemoved(id: number) {
    if (id === selectedId) setSelectedId(null)
  }

  return <section className="min-w-0 space-y-6">
    <div className="flex flex-wrap items-start justify-between gap-4"><div><h1 className="text-[28px] leading-9 font-semibold">Access</h1><p className="text-[15px] text-muted-foreground">Who can read files placed directly in each folder. Admins never see what files say.</p></div><div className="flex items-center gap-3">{status.data && <span className={`inline-flex h-6 items-center rounded-full px-3 text-xs font-medium ${status.data.problems.length ? 'bg-destructive-soft text-destructive' : 'bg-success-soft text-success'}`}>{status.data.problems.length ? `${status.data.problems.length} problems` : 'No problems'}</span>}{status.data?.rules_valid !== false && reloadControl}</div></div>
    {map.data && <div className="flex flex-wrap items-center gap-6 rounded-[14px] border bg-card p-5 shadow-card"><div className="w-full max-w-[380px]"><AccessMap /></div><div><h2 className="text-xl font-semibold">Access map</h2><p className="text-muted-foreground">{map.data.folders.length} folders, {map.data.files.length} files, {map.data.files.filter(file => file.override !== null).length} file-level overrides</p></div></div>}
    {reloadError && <Alert variant="destructive"><AlertDescription>{reloadError}</AlertDescription></Alert>}
    {report && (report.ok ? <section className="space-y-2 text-sm [overflow-wrap:anywhere]">
      <p>Rules reloaded.</p>
      {!report.folders.length && !report.files.length && <p>No access changes.</p>}
      {!!(report.folders.length || report.files.length) && <p>{report.folders.length} {report.folders.length === 1 ? 'folder' : 'folders'} changed.</p>}
      {[...new Set([...report.folders.map(folder => folder.folder), ...report.files.map(file => file.folder)])].sort((a, b) => a.localeCompare(b)).map(path => {
        const folder = report.folders.find(item => item.folder === path)
        const files = report.files.filter(file => file.folder === path)
        const gainedRead = folder?.readers_after.filter(name => !folder.readers_before.includes(name)) ?? []
        const lostRead = folder?.readers_before.filter(name => !folder.readers_after.includes(name)) ?? []
        const gainedAdd = folder?.adders_after.filter(name => !folder.adders_before.includes(name)) ?? []
        const lostAdd = folder?.adders_before.filter(name => !folder.adders_after.includes(name)) ?? []
        const summary = [[gainedRead, 'gained read'], [lostRead, 'lost read'], [gainedAdd, 'gained add'], [lostAdd, 'lost add']] as const
        return <details key={path} className="group min-w-0 rounded-[14px] border bg-card p-2 shadow-card [overflow-wrap:anywhere]">
          <summary className="flex min-h-11 cursor-pointer items-center"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="mr-2 h-4 w-4 shrink-0 group-open:rotate-90"><path d="m9 18 6-6-6-6"/></svg>{path}: {summary.filter(([names]) => names.length).map(([names, action]) => `${names.length} ${action} access`).join(', ') || 'Files affected'}</summary>
          {!!gainedRead.length && <p>Can now read files placed directly here: {gainedRead.join(', ')}</p>}
          {!!lostRead.length && <p>Can no longer read files placed directly here: {lostRead.join(', ')}</p>}
          {!!gainedAdd.length && <p>Can now add: {gainedAdd.join(', ')}</p>}
          {!!lostAdd.length && <p>Can no longer add: {lostAdd.join(', ')}</p>}
          <p>Files affected ({files.length}): {files.map(file => file.name).join(', ') || 'None'}</p>
        </details>
      })}
    </section> : <Alert variant="destructive"><AlertDescription>{report.error}</AlertDescription></Alert>)}
    {status.isError && <Alert variant="destructive"><AlertDescription>{message(status.error)}</AlertDescription></Alert>}
    {status.data && !status.data.rules_valid && <Alert variant="destructive"><AlertDescription>
      <p>Folder rules are invalid. Nobody can read or add files until a valid file loads.</p>
      {status.data.rules_error && <p>{status.data.rules_error}</p>}
      {reloadControl}
    </AlertDescription></Alert>}
    {map.isError && <Alert variant="destructive"><AlertDescription>{message(map.error)}</AlertDescription></Alert>}
    {map.data && status.data?.rules_valid && <div className="grid min-w-0 gap-5 lg:grid-cols-2">
      <section aria-label="Folders" className="min-w-0 space-y-3">
        <h2 className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Folders</h2>
        <div className={`${scrollBox} relative overflow-auto rounded-[14px] border bg-card shadow-card`}><table aria-label="Folders" className="w-full min-w-[560px] text-left text-sm lg:min-w-0"><thead className="sticky top-0 z-10 bg-muted text-xs font-semibold uppercase tracking-[0.06em] text-subtle-foreground"><tr>{['Folder', 'Readers', 'Files', 'Overrides'].map(heading => <th key={heading} scope="col" className="px-[14px] py-3 whitespace-nowrap lg:px-2.5">{heading}</th>)}</tr></thead><tbody>{folderTree(map.data.folders).map(node =>
          <FolderBranch key={node.path} node={node} map={map.data} expanded={expanded}
            toggle={toggle} select={setSelectedId} />)}</tbody></table></div>
      </section>
      <div className="min-w-0">{selected && <FileDetail key={selected.file_id} file={selected}
        folder={map.data.folders.find(folder => folder.folder === selected.folder)} users={map.data.users}
        refresh={refresh} onRemoved={onRemoved} />}</div>
    </div>}
    {status.data && <section role="region" aria-label="Problems" className="min-w-0 space-y-3">
      <h2 className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Problems</h2>
      {!status.data.problems.length && <p className="text-sm text-muted-foreground">No problems</p>}
      {!!status.data.problems.length && <ul className={`${scrollBox} space-y-3 overflow-y-auto`}>{status.data.problems.map(problem => <li key={problem.file_id}
        className="min-w-0 space-y-2 rounded-[14px] border bg-card p-3 text-sm shadow-card [overflow-wrap:anywhere]">
        <p>#{problem.file_id} · <span className="font-mono">{problem.folder}</span> · <span className="inline-flex h-6 items-center rounded-full bg-destructive-soft px-2 text-xs font-medium text-destructive">{problem.status}</span></p>
        <button type="button" className="min-h-11 text-left underline" onClick={() => selectProblem(problem)}>{problem.name}</button>
        <RemoveAction file={problem} onRemoved={onRemoved} refresh={refresh} />
      </li>)}</ul>}
    </section>}
  </section>
}
