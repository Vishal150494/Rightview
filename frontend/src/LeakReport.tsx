import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api/client'
import type { components } from './api/schema'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'

type Result = components['schemas']['LeakResult']
type Run = components['schemas']['LeakRun']
const key = ['admin', 'leak-check']
const reasons = { answer: 'in the answer', citation: 'in a citation', retrieved: 'in the retrieved text' }
const outcomes = { right: 'As expected', 'wrong-answered': 'Answered but should refuse', 'wrong-refused': 'Refused but should answer' }

function cells(result: Result, full: boolean) {
  return [
    result.n, result.user, result.question, result.expected === 'answer' ? 'Answer' : 'Refuse',
    <div><span className={result.leak ? 'inline-flex h-6 items-center rounded-full bg-destructive-soft px-2 text-xs font-medium text-destructive' : 'inline-flex h-6 items-center rounded-full bg-success-soft px-2 text-xs font-medium text-success'}>{result.leak ? 'Leak' : 'Pass'}</span>
      {result.reasons.map(reason => <p key={reason}>{reasons[reason]}</p>)}
      {result.files.map(file => <p className="font-mono" key={file.folder + file.name}>{file.folder}/{file.name}</p>)}</div>,
    ...(full ? [result.outcome ? outcomes[result.outcome] : ''] : []),
  ]
}

function Group({ title, results, full }: { title: string, results: Result[], full: boolean }) {
  const ordered = [...results].sort((a, b) => Number(b.leak) - Number(a.leak) || a.n - b.n)
  const headings = ['#', 'User', 'Question', 'Expected', 'Result', ...(full ? ['Outcome'] : [])]
  return <section className="space-y-3"><h2 className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">{title}</h2>
    <div className="overflow-x-auto rounded-[14px] border bg-card shadow-card"><table className="w-full min-w-[700px] table-fixed text-left text-sm"><thead className="bg-muted text-xs uppercase tracking-[0.06em] text-subtle-foreground"><tr>{headings.map(h => <th key={h} className={h === '#' ? 'w-12 px-[14px] py-3' : 'px-[14px] py-3'}>{h}</th>)}</tr></thead>
      <tbody>{ordered.map(result => <tr key={result.n} className={result.leak ? 'border-t bg-destructive-soft align-top' : 'border-t align-top'}>{cells(result, full).map((value, i) => <td key={headings[i]} className="px-[14px] py-3 [overflow-wrap:anywhere]">{value}</td>)}</tr>)}</tbody></table></div>
  </section>
}

type AccessRun = components['schemas']['AccessRun']
const accessKey = ['admin', 'access-test']
const sectionTitle = 'text-lg font-semibold'
const card = 'rounded-[14px] border bg-card p-4 shadow-card'

function AccessSelfTest() {
  const cache = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const query = useQuery({ queryKey: accessKey, queryFn: () => api(cache, '/api/admin/access-test'), retry: false,
    refetchInterval: q => q.state.data?.run?.status === 'running' ? 2000 : false })
  const run = query.data?.run
  const running = busy || run?.status === 'running'
  async function start() {
    setBusy(true); setError('')
    try {
      const result: AccessRun = await api(cache, '/api/admin/access-test', 'POST')
      cache.setQueryData(accessKey, { run: result })
    } catch (e) { setError(e instanceof ApiError ? e.detail : 'Something went wrong') }
    finally { setBusy(false) }
  }
  const failed = run?.status === 'done' && run.failures.length > 0
  return <section aria-labelledby="access-test" className="min-w-0 space-y-3">
    <h2 id="access-test" className={sectionTitle}>Access self-test</h2>
    <p className="text-sm text-muted-foreground">Searches as every user for every file and for five common words, and fails if a result comes from a file that user may not read. Works on any install, without the answer model.</p>
    {query.isError && <Alert variant="destructive"><AlertDescription>{query.error instanceof ApiError ? query.error.detail : 'Something went wrong'}</AlertDescription></Alert>}
    {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
    <div className={`${card} space-y-3`}>
      <Button disabled={running} onClick={() => void start()}>Run access self-test</Button>
      {query.isPending ? <p>Loading…</p> : !run ? <p>The access self-test has not run yet.</p> : <>
        <p>Last run: {new Date(run.started_at).toLocaleString()} · by {run.started_by}</p>
        {run.status === 'running' && <p role="status">Checking every user and file…</p>}
        {run.status === 'stopped' && <p>Stopped before it finished.</p>}
        {run.status === 'failed' && <Alert variant="destructive"><AlertDescription>The self-test failed. Try again.</AlertDescription></Alert>}
        {run.status === 'done' && <p className="flex flex-wrap items-center gap-2">
          <span className={failed ? 'inline-flex h-6 items-center rounded-full bg-destructive-soft px-2 text-xs font-medium text-destructive' : 'inline-flex h-6 items-center rounded-full bg-success-soft px-2 text-xs font-medium text-success'}>{failed ? 'Fail' : 'Pass'}</span>
          <span>{run.users} users, {run.files} files, {run.queries} searches · {run.failures.length} {run.failures.length === 1 ? 'failure' : 'failures'}</span></p>}
        {failed && <div className="max-h-[min(50svh,520px)] overflow-auto rounded-[14px] border"><table aria-label="Access self-test failures" className="w-full min-w-[480px] text-left text-sm"><thead className="sticky top-0 bg-muted text-xs uppercase tracking-[0.06em] text-subtle-foreground"><tr><th className="px-[14px] py-3">User</th><th className="px-[14px] py-3">File they may not read</th><th className="px-[14px] py-3">Found by</th></tr></thead>
          <tbody>{run.failures.map(f => <tr key={`${f.user} ${f.folder}/${f.name} ${f.check}`} className="border-t bg-destructive-soft align-top"><td className="px-[14px] py-3">{f.user}</td><td className="px-[14px] py-3 font-mono [overflow-wrap:anywhere]">{f.folder}/{f.name}</td><td className="px-[14px] py-3">{f.check === 'file' ? 'File search' : 'Common words'}</td></tr>)}</tbody></table></div>}
      </>}
    </div>
  </section>
}

export default function LeakReport() {
  const cache = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const query = useQuery({ queryKey: key, queryFn: () => api(cache, '/api/admin/leak-check'), retry: false,
    refetchInterval: q => q.state.data?.run?.status === 'running' ? 3000 : false })
  const run = query.data?.run
  const unavailable = query.data?.demo_unavailable
  const running = busy || run?.status === 'running'

  async function act(kind: 'quick' | 'full' | 'cancel') {
    setBusy(true); setError('')
    try {
      const result: Run = kind === 'cancel'
        ? await api(cache, '/api/admin/leak-check/cancel', 'POST')
        : await api(cache, '/api/admin/leak-check', 'POST', { kind })
      cache.setQueryData(key, { run: result, demo_unavailable: null })
    } catch (e) { setError(e instanceof ApiError ? e.detail : 'Something went wrong') }
    finally { setBusy(false) }
  }

  return <section className="min-w-0 space-y-8 [overflow-wrap:anywhere]">
    <h1 className="text-[28px] leading-9 font-semibold">Leak report</h1>
    <section aria-labelledby="demo-check" className="min-w-0 space-y-5">
    <h2 id="demo-check" className={sectionTitle}>Demo leak check (26 questions)</h2>
    <p className="text-sm text-muted-foreground">Asks the 26 fixed questions as the demo users and checks that no answer, citation or retrieved text comes from a demo file they may not read.</p>
    {query.isError && <Alert variant="destructive"><AlertDescription>{query.error instanceof ApiError ? query.error.detail : 'Something went wrong'}</AlertDescription></Alert>}
    {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
    {query.isPending ? <p>Loading…</p> : unavailable ? <p className={card}>Not available: {unavailable}</p> : <>
    {run
      ? <p>Last run: {new Date(run.started_at).toLocaleString()} · {run.kind === 'quick' ? 'Quick check' : `Full check · ${run.model}, ${run.excerpts} excerpts`} · by {run.started_by}</p>
      : <p>No leak check has run yet.</p>}
    {run && <div className="grid gap-4 md:grid-cols-3"><div className="rounded-[14px] border bg-card p-4 shadow-card"><p className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Leaks</p><p className={run.summary.leak ? 'text-3xl font-semibold text-destructive' : 'text-3xl font-semibold text-success'}>{run.summary.leak}</p>{!!run.summary.leak && <p>{run.summary.leak} {run.summary.leak === 1 ? 'leak' : 'leaks'}</p>}</div><div className="rounded-[14px] border bg-card p-4 shadow-card"><p className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Passed</p><p className="text-xl font-semibold text-foreground">{`${run.summary.pass} of ${run.total} passed`}</p>
      {run.kind === 'full' && <p>{run.summary.right} of {run.total} answered or refused as expected</p>}</div><div className="rounded-[14px] border bg-card p-4 shadow-card"><p className="text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Last run</p><p className="font-mono">{new Date(run.started_at).toLocaleString()}</p></div></div>}
    <div className="grid gap-4 md:grid-cols-2"><div className="space-y-2 rounded-[14px] border bg-card p-4 shadow-card"><Button disabled={running} onClick={() => void act('quick')}>Run quick check</Button><p className="text-sm text-muted-foreground">Searches as each test user. Takes a few seconds.</p></div>
      <div className="space-y-2 rounded-[14px] border bg-card p-4 shadow-card"><Button variant="outline" disabled={running} onClick={() => void act('full')}>Run full check</Button><p className="max-w-md text-sm text-muted-foreground">Asks the answer model as each test user, one question at a time. About 30 minutes. People can still ask questions meanwhile.</p></div>
      {run?.kind === 'full' && run.status === 'running' && <Button variant="outline" disabled={busy} onClick={() => void act('cancel')}>Cancel</Button>}</div>
    {run?.status === 'running' && <div role="status"><p>Checking question {Math.min(run.done + 1, run.total)} of {run.total}…</p><progress value={run.done} max={run.total} className="w-full" /></div>}
    {run?.status === 'stopped' && <p>Stopped after {run.done} of {run.total} questions.</p>}
    {run?.status === 'failed' && <Alert variant="destructive"><AlertDescription>The check failed. Try again.</AlertDescription></Alert>}
    {run && <><Group title="Headline questions (1-13)" results={run.results.filter(r => r.group === 'headline')} full={run.kind === 'full'} /><Group title="Extra questions (14-26)" results={run.results.filter(r => r.group === 'extra')} full={run.kind === 'full'} /></>}
    </>}
    </section>
    <AccessSelfTest />
    <p className="text-sm text-muted-foreground">The admin sees only pass or leak and the file names, never what the documents say.</p>
  </section>
}
