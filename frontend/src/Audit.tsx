import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError } from './api/client'
import { Button } from './components/ui/button'
import { Alert, AlertDescription } from './components/ui/alert'

type Entry = components['schemas']['AuditEntry']
const actions = ['question', 'add', 'replace', 'delete', 'move', 'remove', 'override_set', 'override_remove', 'rules_reload', 'audit_clear']

function list(value: unknown) {
  return Array.isArray(value) ? value.map(item => typeof item === 'string' ? item === 'everyone' ? 'Everyone' : item.replace(/^(role|user):/, '') : String(item)).join(', ') || 'Nobody' : value === null ? 'folder rule' : String(value ?? '')
}

function details(entry: Entry) {
  const d = entry.details
  if (!d) return ''
  if (entry.action === 'override_set') return `${list(d.before)} → ${list(d.after)}`
  if (entry.action === 'override_remove') return `removed ${list(d.before)}`
  if (entry.action === 'rules_reload') {
    const folders = Array.isArray(d.folders) ? d.folders.length : 0
    const files = Array.isArray(d.files) ? d.files.length : 0
    return d.ok ? `ok, ${folders} ${folders === 1 ? 'folder' : 'folders'} and ${files} ${files === 1 ? 'file' : 'files'} changed` : 'failed'
  }
  if (entry.action === 'audit_clear') return `deleted ${d.deleted} entries up to #${d.up_to_id}`
  if ((entry.action === 'remove' || entry.action === 'delete') && 'override' in d) return `override was ${list(d.override)}`
  return JSON.stringify(d)
}

function values(entry: Entry) {
  return [String(entry.id), new Date(entry.occurred_at).toLocaleString(), entry.username, entry.action,
    entry.name ? `${entry.folder}/${entry.name}${entry.new_folder ? ` → ${entry.new_folder}` : ''}` : '',
    entry.action === 'question' ? entry.question ?? '' : '', entry.outcome ?? '',
    entry.sent_files?.map(file => file.name).join(', ') ?? '', entry.cited_files?.map(file => file.name).join(', ') ?? '', details(entry)]
}
function actionColour(entry: Entry) {
  if (entry.outcome?.toLowerCase().includes('fail') || ['delete', 'remove'].includes(entry.action)) return 'bg-destructive-soft text-destructive'
  if (entry.outcome?.toLowerCase().includes('stop')) return 'bg-warning-soft text-warning-foreground'
  if (entry.action === 'question') return 'bg-secondary text-secondary-foreground'
  if (['add', 'replace', 'move'].includes(entry.action)) return 'bg-success-soft text-success'
  return 'bg-muted text-muted-foreground'
}
const headings = ['#', 'Time', 'User', 'Action', 'File', 'Question', 'Outcome', 'Sent', 'Cited', 'Details']

export default function Audit() {
  const cache = useQueryClient()
  const [action, setAction] = useState('')
  const [username, setUsername] = useState('')
  const [older, setOlder] = useState<Entry[]>([])
  const [next, setNext] = useState<number | null | undefined>()
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const map = useQuery({ queryKey: ['admin', 'map'], queryFn: () => api(cache, '/api/admin/access-map'), retry: false })
  const page = useQuery({ queryKey: ['audit', action, username], retry: false,
    queryFn: () => api(cache, '/api/admin/audit', 'GET', { limit: 50, action: action || null, username: username || null }) })
  const entries = [...(page.data?.entries ?? []), ...older]
  const usernames = map.data ? map.data.users.map(user => user.username) : [...new Set(entries.map(entry => entry.username))]
  const newest = page.data?.entries[0]?.id
  const cursor = next === undefined ? page.data?.next_before : next

  function filter(set: (value: string) => void, value: string) {
    set(value); setOlder([]); setNext(undefined); setConfirm(false); setError('')
  }
  function fail(e: unknown) { setError(e instanceof ApiError && e.status === 503 ? 'Audit log unavailable' : e instanceof ApiError ? e.detail : 'Audit log unavailable') }
  async function loadOlder() {
    if (cursor == null) return
    setBusy(true)
    try {
      const result = await api(cache, '/api/admin/audit', 'GET', { limit: 50, before: cursor, action: action || null, username: username || null })
      setOlder(current => [...current, ...result.entries]); setNext(result.next_before)
    } catch (e) { fail(e) } finally { setBusy(false) }
  }
  async function clear() {
    if (newest == null) return
    setBusy(true); setError('')
    try {
      const result = await api(cache, '/api/admin/audit/clear', 'POST', { up_to_id: newest })
      setNotice(`Deleted ${result.deleted} entries`); setConfirm(false); setOlder([]); setNext(undefined)
      await page.refetch()
    } catch (e) { fail(e) } finally { setBusy(false) }
  }
  const queryError = page.error instanceof ApiError && page.error.status !== 503 ? page.error.detail : 'Audit log unavailable'
  return <section className="min-w-0 space-y-5 [overflow-wrap:anywhere]">
    <h1 className="text-[28px] leading-9 font-semibold">Audit log</h1>
    <div className="flex flex-wrap gap-4">
      <label>Action <select aria-label="Action" value={action} onChange={e => filter(setAction, e.target.value)} className="min-h-11 rounded border bg-background p-2"><option value="">All</option>{actions.map(item => <option key={item}>{item}</option>)}</select></label>
      <label>User <select aria-label="User" value={username} onChange={e => filter(setUsername, e.target.value)} className="min-h-11 rounded border bg-background p-2"><option value="">All</option>{usernames.map(user => <option key={user}>{user}</option>)}</select></label>
    </div>
    {(page.isError || error) && <Alert variant="destructive"><AlertDescription>{error || queryError}</AlertDescription></Alert>}
    {notice && <p role="status">{notice}</p>}
    {newest != null && <div className="space-y-2"><Button variant="destructive" disabled={busy || !!action || !!username} onClick={() => setConfirm(true)}>Clear log</Button>
      {confirm && <div className="space-y-2"><p>Delete the whole log up to the newest entry shown, except questions still being answered? This can't be undone.</p><div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={() => setConfirm(false)}>Cancel</Button><Button variant="destructive" disabled={busy} onClick={() => void clear()}>Confirm clear</Button></div></div>}</div>}
    {page.data && !entries.length && <p>{action || username ? 'No results found.' : 'No audit entries yet.'}</p>}
    {!!entries.length && <><div className="hidden overflow-x-auto rounded-[14px] border bg-card shadow-card md:block"><table className="w-full table-fixed text-left text-sm"><thead className="bg-muted text-xs uppercase"><tr>{headings.map(h => <th key={h} className={h === '#' ? 'w-12 px-[14px] py-3' : 'px-[14px] py-3'}>{h}</th>)}</tr></thead><tbody>{entries.map(entry => <tr key={entry.id} className="border-t align-top">{values(entry).map((value, i) => <td key={headings[i]} className={`px-[14px] py-3 [overflow-wrap:anywhere] ${i === 1 ? 'font-mono text-muted-foreground' : i === 4 ? 'font-mono' : ''}`}>{i === 3 ? <span className={`inline-flex h-6 items-center rounded-full px-2 text-xs font-medium ${actionColour(entry)}`}>{value}</span> : value}</td>)}</tr>)}</tbody></table></div>
    <div className="space-y-3 md:hidden">{entries.map(entry => <article key={entry.id} className="space-y-1 rounded border bg-card p-3 text-sm">{values(entry).map((value, i) => value && <p key={headings[i]}><strong>{headings[i]}: </strong><span>{value}</span></p>)}</article>)}</div></>}
    {cursor != null && <Button variant="outline" disabled={busy} onClick={() => void loadOlder()}>Load older</Button>}
  </section>
}
