import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { components } from './api/schema'
import { api, ApiError } from './api/client'
import { Dialog } from '@base-ui/react/dialog'
import { Button, buttonVariants } from './components/ui/button'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import { Alert, AlertDescription } from './components/ui/alert'

type Entry = components['schemas']['AuditEntry']
const actions = ['question', 'add', 'replace', 'delete', 'move', 'remove', 'folder', 'override_set', 'override_remove', 'rules_reload', 'audit_clear', 'export', 'user_add', 'user_remove', 'password_reset', 'password_change']
const DAY = 86_400_000
const pad = (n: number) => String(n).padStart(2, '0')
// The table shows local times, so the export dates are local calendar days too.
function localDate(daysAgo = 0) {
  const now = new Date()
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysAgo)
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`
}
/** The UTC instants for the start of From and the end of To in the browser's time zone. */
function exportHref(from: string, to: string) {
  const [fy, fm, fd] = from.split('-').map(Number)
  const [ty, tm, td] = to.split('-').map(Number)
  const start = new Date(fy, fm - 1, fd)
  const end = new Date(new Date(ty, tm - 1, td + 1).getTime() - 1)
  return '/api/admin/audit/export?' + new URLSearchParams({
    start: start.toISOString(), end: end.toISOString(), label_start: from, label_end: to,
  })
}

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
  if (entry.action === 'export') return `${d.start} to ${d.end}, ${d.rows} rows`
  if (['user_add', 'user_remove', 'password_reset', 'password_change'].includes(entry.action)) return String(d.username)
  if (entry.action === 'folder' && d.deleted) return 'folder deleted'
  if (entry.action === 'folder' && 'readers' in d) return `${'before' in d ? 'access changed' : 'created'}: files placed directly here can be read by ${d.everyone ? 'Everyone' : list(d.readers)}. Can add: ${list(d.adders)}`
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
  if (entry.outcome?.toLowerCase().includes('fail') || entry.details?.ok === false || ['delete', 'remove', 'override_remove'].includes(entry.action)) return 'bg-destructive-soft text-destructive'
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
  const [exporting, setExporting] = useState(false)
  const [from, setFrom] = useState(() => localDate(29))
  const [to, setTo] = useState(() => localDate())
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
  const span = from && to ? Math.round((Date.parse(to) - Date.parse(from)) / DAY) + 1 : 0
  const exportError = !from || !to ? 'Choose both dates.' : span < 1 ? 'From must be on or before To.' : span > 366 ? 'Choose at most 366 days.' : ''
  function openExport() { setFrom(localDate(29)); setTo(localDate()); setExporting(true) }
  const queryError = page.error instanceof ApiError && page.error.status !== 503 ? page.error.detail : 'Audit log unavailable'
  return <section className="min-w-0 space-y-5 [overflow-wrap:anywhere]">
    <header className="flex flex-wrap items-center justify-between gap-4"><h1 className="text-[28px] leading-9 font-semibold">Audit log</h1><div className="flex flex-wrap gap-2"><Button variant="outline" onClick={openExport}>Download log</Button>{newest != null && <Button variant="destructive" disabled={busy || !!action || !!username} onClick={() => setConfirm(true)}>Clear log</Button>}</div></header>
    <Dialog.Root open={exporting} onOpenChange={open => { setExporting(open); if (!open) void page.refetch() }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Popup className="fixed bottom-3 left-1/2 z-50 max-h-[calc(100dvh-1.5rem)] w-[calc(100%-1.5rem)] max-w-md -translate-x-1/2 space-y-3 overflow-y-auto rounded-[14px] border bg-card p-4 text-card-foreground shadow-card md:bottom-auto md:top-1/2 md:-translate-y-1/2 [overflow-wrap:anywhere]">
          <Dialog.Title className="font-semibold">Download log</Dialog.Title>
          <Dialog.Description className="text-sm text-muted-foreground">A CSV file of the log from the first day to the last, both included. Days are in your time zone, like the times in the table. The download is recorded in the log.</Dialog.Description>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="min-w-0 space-y-2"><Label htmlFor="audit-from">From</Label><Input id="audit-from" type="date" className="dark:[color-scheme:dark]" value={from} onChange={e => setFrom(e.target.value)} /></div>
            <div className="min-w-0 space-y-2"><Label htmlFor="audit-to">To</Label><Input id="audit-to" type="date" className="dark:[color-scheme:dark]" value={to} onChange={e => setTo(e.target.value)} /></div>
          </div>
          {exportError && <p role="alert" className="text-sm text-destructive">{exportError}</p>}
          <div className="flex flex-wrap gap-2">
            {exportError ? <Button disabled>Download CSV</Button>
              : <a className={buttonVariants()} href={exportHref(from, to)} download>Download CSV</a>}
            <Dialog.Close render={<Button variant="outline" />}>Close</Dialog.Close>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
    <div className="flex flex-wrap gap-4">
      <label>Action <select aria-label="Action" value={action} onChange={e => filter(setAction, e.target.value)} className="min-h-11 rounded border bg-background p-2"><option value="">All</option>{actions.map(item => <option key={item}>{item}</option>)}</select></label>
      <label>User <select aria-label="User" value={username} onChange={e => filter(setUsername, e.target.value)} className="min-h-11 rounded border bg-background p-2"><option value="">All</option>{usernames.map(user => <option key={user}>{user}</option>)}</select></label>
    </div>
    {(page.isError || error) && <Alert variant="destructive"><AlertDescription>{error || queryError}</AlertDescription></Alert>}
    {notice && <p role="status">{notice}</p>}
    {newest != null && confirm && <div className="space-y-2"><p>Delete the whole log up to the newest entry shown, except questions still being answered? This can't be undone.</p><div className="flex gap-2"><Button variant="outline" disabled={busy} onClick={() => setConfirm(false)}>Cancel</Button><Button variant="destructive" disabled={busy} onClick={() => void clear()}>Confirm clear</Button></div></div>}
    {page.data && !entries.length && <p>{action || username ? 'No results found.' : 'No audit entries yet.'}</p>}
    {!!entries.length && <div className="overflow-x-auto rounded-[14px] border bg-card shadow-card"><table className="w-full min-w-[1000px] table-fixed text-left text-sm"><thead className="bg-muted text-xs uppercase tracking-[0.06em] text-subtle-foreground"><tr>{headings.map(h => <th key={h} className={h === '#' ? 'w-12 px-[14px] py-3' : 'px-[14px] py-3'}>{h}</th>)}</tr></thead><tbody>{entries.map(entry => <tr key={entry.id} className="border-t align-top">{values(entry).map((value, i) => <td key={headings[i]} className={`px-[14px] py-3 [overflow-wrap:anywhere] ${i === 1 ? 'font-mono text-muted-foreground' : [4, 7, 8].includes(i) ? 'font-mono' : ''}`}>{i === 3 ? <span className={`inline-flex min-h-6 items-center rounded-full px-2 text-xs font-medium ${actionColour(entry)}`}>{value}</span> : value}</td>)}</tr>)}</tbody></table></div>}
    {cursor != null && <Button variant="outline" disabled={busy} onClick={() => void loadOlder()}>Load older</Button>}
  </section>
}
