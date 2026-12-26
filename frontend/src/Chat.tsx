import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, sessionKey } from './api/client'
import type { components } from './api/schema'
import { CONNECTION_LOST, askStream } from './api/stream'
import type { FinalPayload } from './api/streamEvents'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'
import { Card, CardContent } from './components/ui/card'
import { ArrowUp, FileText, Lock, MessageSquare, Plus, ShieldCheck, TriangleAlert } from 'lucide-react'
import { AccessMap } from './AccessMap'

type Turn = {
  id?: number
  question: string
  text: string
  status: components['schemas']['HistoryEntry']['status'] | 'error'
  progress?: string
  sources?: FinalPayload['sources']
}

function Answer({ turn }: { turn: Turn }) {
  if (turn.status === 'error') {
    return <div data-status={turn.status}><Alert variant="destructive"><TriangleAlert size={20} strokeWidth={1.75} /><AlertDescription>{turn.text}</AlertDescription></Alert></div>
  }
  if (turn.status === 'hidden' || turn.status === 'failed' || (turn.status === 'stopped' && !turn.text)) {
    const text = {
      hidden: 'This answer is hidden. You no longer have access to a file it used, or the file has changed or been removed.',
      stopped: 'Stopped before an answer.',
      failed: "Rightview couldn't answer this one.",
    }[turn.status]
    return <p data-status={turn.status} className="text-muted-foreground">{text}</p>
  }
  const provisional = turn.status === 'running' || turn.status === 'stopped'
  return (
    <div data-status={turn.status} className={provisional ? 'text-muted-foreground' : turn.sources?.length ? 'rounded-[14px] border bg-card px-[18px] py-4 text-foreground shadow-card' : 'rounded-[14px] border border-dashed border-input bg-muted p-4 text-foreground'}>
      {turn.status === 'stopped' && <p className="mb-2 text-xs font-semibold uppercase text-warning-foreground">Stopped (not a final answer)</p>}
      {turn.status === 'running' && <p className="mb-2 text-xs font-medium">{turn.progress && <span className="mr-2 inline-flex gap-1">{[0, 1, 2].map(i => <span key={i} className="size-[7px] rounded-full bg-accent motion-safe:animate-pulse" />)}</span>}
        {turn.progress ?? 'Still being answered.'}
      </p>}
      {turn.status === 'answered' && !turn.sources?.length && <Lock size={20} strokeWidth={1.75} />}<p className="whitespace-pre-wrap text-base leading-[26px]">{turn.text}</p>{turn.status === 'answered' && !turn.sources?.length && <p className="mt-2 text-[13px] text-subtle-foreground">Nothing from files outside your access was read.</p>}
      {!!turn.sources?.length && (
        <div className="mt-4 border-t pt-3 text-sm">
          <h3 className="text-xs font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Sources</h3>
          <ul className="mt-2 flex flex-wrap gap-2 text-muted-foreground">
            {turn.sources.map(source => (
              <li key={source.file_id + '-' + source.page} className="inline-flex min-h-8 items-center gap-2 rounded-md bg-secondary px-2 font-mono text-[13px] text-secondary-foreground"><FileText size={14} strokeWidth={1.75} />
                {source.folder} / {source.name}, page {source.page}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export default function Chat({ username, visible }: { username: string, visible: boolean }) {
  const cache = useQueryClient()
  const [live, setLive] = useState<Turn[]>([])
  const [saved, setSaved] = useState<components['schemas']['HistoryPage']>()
  const [showSaved, setShowSaved] = useState(true)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<{ before?: number }>()
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const [draft, setDraft] = useState('')
  const active = useRef<AbortController | null>(null)
  const reading = useRef<AbortController | null>(null)
  const deletingRequest = useRef<AbortController | null>(null)
  const before = useRef<number | undefined>(undefined)
  const input = useRef<HTMLTextAreaElement>(null)
  const chatVisible = useRef(visible)
  const follow = useRef(true)
  const scrollTop = useRef(0)
  const running = live.at(-1)?.status === 'running'
  const canSend = !running && !deleting && !!draft.trim() && draft.length <= 500
  const savedEntries = showSaved ? saved?.entries ?? [] : []
  const liveTurns = live.filter(turn => turn.status === 'stopped' ||
    !savedEntries.some(entry => entry.id === turn.id && entry.status !== 'running'))
  const turns: Turn[] = [
    ...savedEntries.filter(entry => !liveTurns.some(turn => turn.id === entry.id))
      .map(entry => ({ id: entry.id, question: entry.question, text: entry.answer ?? '',
        status: entry.status, sources: entry.sources })),
    ...liveTurns,
  ].sort((a, b) => (a.id ?? Infinity) - (b.id ?? Infinity))

  const loadHistory = useCallback(async (cursor?: number) => {
    reading.current?.abort()
    const controller = new AbortController()
    reading.current = controller
    setLoading(true)
    setLoadError(undefined)
    try {
      const result = await api(cache, '/api/history', 'GET', cursor === undefined ? undefined : { before: cursor }, controller.signal)
      if (!controller.signal.aborted) {
        if (result.username !== username) {
          void cache.resetQueries({ queryKey: sessionKey, exact: true })
          return
        }
        before.current = result.entries.at(-1)?.id ?? cursor
        setSaved(previous => cursor === undefined ? result : {
          ...result, entries: [...(previous?.entries ?? []), ...result.entries],
        })
      }
    } catch {
      if (!controller.signal.aborted) setLoadError({ before: cursor })
    } finally {
      if (reading.current === controller) {
        reading.current = null
        setLoading(false)
      }
    }
  }, [cache, username])

  useEffect(() => {
    if (visible && showSaved) void loadHistory()
    return () => {
      reading.current?.abort()
      reading.current = null
    }
  }, [visible, showSaved, loadHistory])

  useLayoutEffect(() => {
    chatVisible.current = visible
    if (!visible) {
      setSaved(undefined)
      setLive(previous => previous.filter(turn => turn.status === 'running'))
      follow.current = true
    }
  }, [visible])

  useEffect(() => {
    const abort = () => {
      active.current?.abort()
      reading.current?.abort()
      deletingRequest.current?.abort()
    }
    window.addEventListener('pagehide', abort)
    return () => { window.removeEventListener('pagehide', abort); abort() }
  }, [])
  useEffect(() => {
    if (!visible) return
    scrollTop.current = document.scrollingElement?.scrollTop ?? 0
    const onScroll = () => {
      const root = document.scrollingElement
      if (!root) return
      const top = root.scrollTop
      if (root.scrollHeight - top - root.clientHeight < 2) follow.current = true
      // A change in content height alone can leave a gap below the viewport.
      else if (top < scrollTop.current) follow.current = false
      scrollTop.current = top
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [visible])
  useLayoutEffect(() => {
    const root = document.scrollingElement
    if (visible && follow.current && turns.length && root) {
      root.scrollTop = root.scrollHeight
      scrollTop.current = root.scrollTop
    }
  }, [visible, live, saved, turns.length])

  function updateLast(change: (turn: Turn) => Turn) {
    const wasVisible = chatVisible.current
    setLive(previous => {
      const last = previous.at(-1)
      if (!last) return previous
      const updated = change(last)
      if (updated === last) return previous
      const earlier = previous.slice(0, -1)
      return wasVisible || updated.status === 'running' ? [...earlier, updated] : earlier
    })
  }

  function cancel(clear: boolean) {
    active.current?.abort()
    active.current = null
    if (clear) {
      setShowSaved(false)
      setSaved(undefined)
      setLoading(false)
      setLoadError(undefined)
      setDeleteError('')
      setLive([])
      setDraft('')
      follow.current = true
    } else if (running) {
      updateLast(turn => ({ ...turn, status: 'stopped' }))
    }
    input.current?.focus({ preventScroll: true })
  }

  async function remove(id?: number) {
    if (deletingRequest.current) return
    if (id === undefined && !window.confirm("Delete all your questions and answers? This can't be undone. The audit log keeps the questions.")) return
    if (id === undefined && active.current) cancel(false)
    const controller = new AbortController()
    deletingRequest.current = controller
    setDeleting(true)
    setDeleteError('')
    try {
      if (id === undefined) await api(cache, '/api/history', 'DELETE', undefined, controller.signal)
      else await api(cache, '/api/history/{entry_id}', 'DELETE', { entry_id: id }, undefined, controller.signal)
        .catch(error => {
          if (!(error instanceof ApiError) || error.status !== 404) throw error
        })
      if (controller.signal.aborted) return
      reading.current?.abort()
      reading.current = null
      setLoading(false)
      if (id === undefined) {
        setSaved({ username, entries: [], has_more: false })
        setLive([])
        setLoadError(undefined)
      } else {
        setSaved(previous => previous && { ...previous, entries: previous.entries.filter(entry => entry.id !== id) })
        setLive(previous => previous.filter(turn => turn.id !== id))
      }
    } catch (error) {
      if (!controller.signal.aborted) setDeleteError(error instanceof ApiError ? error.detail : 'Could not delete history.')
    } finally {
      deletingRequest.current = null
      if (!controller.signal.aborted) setDeleting(false)
    }
  }

  async function send() {
    if (!canSend || active.current) return
    const controller = new AbortController()
    active.current = controller
    const question = draft.trim()
    setDraft('')
    setLive(previous => [...previous, { question, text: '', status: 'running', progress: 'Sending…' }])

    function fail(detail: string) {
      updateLast(turn => ({ ...turn, text: detail, status: 'error' }))
    }

    try {
      await askStream(cache, question, controller.signal, {
        onHistoryId: id => updateLast(turn => ({ ...turn, id })),
        onQueued: ahead => updateLast(turn => ({
          ...turn,
          progress: `Waiting for ${ahead} earlier ${ahead === 1 ? 'question' : 'questions'}…`,
        })),
        onStarted: () => updateLast(turn => ({ ...turn, progress: 'Reading your documents…' })),
        onDelta: text => updateLast(turn => ({ ...turn, text: turn.text + text, progress: 'Checking access…' })),
        onFinal: result => updateLast(turn => ({
          ...turn, status: 'answered', text: result.answer,
          sources: result.refused ? [] : result.sources,
        })),
        onError: fail,
      })
    } catch (error) {
      if (!controller.signal.aborted) fail(error instanceof ApiError ? error.detail : CONNECTION_LOST)
    } finally {
      if (active.current === controller) {
        active.current = null
        updateLast(turn => turn.status === 'running' ? { ...turn, status: 'stopped' } : turn)
        input.current?.focus({ preventScroll: true })
      }
    }
  }

  if (!visible) return null

  return (
    <section className="mx-auto max-w-[760px] space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[28px] leading-9 font-semibold">Ask your documents</h1><span className="rounded-full bg-secondary px-3 py-1 text-xs text-secondary-foreground"><ShieldCheck className="mr-1 inline" size={16} strokeWidth={1.75} />Access checked on every answer</span>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => cancel(true)}><Plus size={20} strokeWidth={1.75} />New chat</Button>
          <Button variant="outline" disabled={deleting} onClick={() => void remove()}>Clear history</Button>
        </div>
      </div>
      {deleteError && <p role="alert" className="text-destructive">{deleteError}</p>}
      {showSaved && loading && <p role="status" className="text-sm text-muted-foreground">Loading chat history…</p>}
      {showSaved && loadError && <div className="flex items-center gap-2 text-sm">
        <p role="alert">Could not load chat history.</p>
        <Button variant="outline" size="sm" onClick={() => void loadHistory(loadError.before)}>Retry</Button>
      </div>}
      {(!showSaved || saved?.has_more) && <Button variant="outline" disabled={loading}
        onClick={() => {
          if (!showSaved) {
            follow.current = true
            setShowSaved(true)
          } else {
            follow.current = false
            void loadHistory(before.current)
          }
        }}>Show earlier questions</Button>}
      {!turns.length && <div className="mx-auto space-y-4 text-center">
        <AccessMap className="mx-auto w-full max-w-[560px]" />
        <div className="flex flex-wrap justify-center gap-x-4 gap-y-2 text-sm"><span className="inline-flex items-center gap-2"><span className="size-3 rounded-sm bg-primary" />Lit: has files you can read</span><span className="inline-flex items-center gap-2"><span className="size-3 rounded-sm border border-dashed border-input" />Dark: locked for you</span></div>
        <p className="text-[40px] leading-[48px] font-semibold">Ask about any document you can see</p>
      <p className="text-sm leading-6 text-muted-foreground">
        Each question is answered on its own. Your questions and answers are saved until you delete them.
        They are shown only to your account. The restricted audit log also keeps questions.
      </p><p className="text-xs font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Try asking</p>
      {['How many earned leave days do I get per year?', 'What was my net pay in November?', 'What is the daily meal limit when travelling?'].map(question => <button key={question} type="button" onClick={() => { setDraft(question); input.current?.focus() }} className="mx-auto flex min-h-11 w-full max-w-[520px] items-center gap-3 rounded-[14px] border bg-card px-4 text-left shadow-card"><MessageSquare size={20} strokeWidth={1.75} className="text-primary" />{question}</button>)}
      </div>}
      <ol className="space-y-6 [overflow-wrap:anywhere] empty:hidden">
        {turns.map((turn, index) => (
          <li key={turn.id ?? `live-${index}`} className="space-y-3">
            <h2 className="ml-auto w-fit max-w-[80%] whitespace-pre-wrap rounded-[14px_14px_4px_14px] bg-brand-navy px-4 py-2 text-base leading-[26px] text-white dark:bg-[#1C2E4A]">
              {turn.question}
            </h2>
            <div aria-live="polite"><Answer turn={turn} /></div>
            {turn.id !== undefined && turn.status !== 'running' && <Button size="sm" variant="ghost"
              disabled={deleting} aria-label={`Delete question: ${turn.question}`}
              onClick={() => void remove(turn.id)}>Delete</Button>}
          </li>
        ))}
      </ol>
      <Card className="sticky bottom-0 rounded-[14px] border border-input bg-card py-3 shadow-card ring-0">
        <CardContent className="px-3">
          <form onSubmit={event => { event.preventDefault(); void send() }}>
            <label htmlFor="question" className="sr-only">Your question</label>
            <textarea id="question" ref={input} rows={2} maxLength={500} value={draft}
              aria-describedby="count" placeholder="Ask about a policy or document…"
              className="block w-full resize-y border-0 bg-transparent text-base leading-[26px] focus-visible:outline-2"
              onChange={event => setDraft(event.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void send()
                }
              }} />
            <div className="mt-3 flex items-center gap-2">
              <span id="count" className={`mr-auto text-xs ${draft.length >= 450 ? 'text-warning-foreground' : 'text-muted-foreground'}`}>{draft.length} / 500 · {500 - draft.length} left</span><span className="hidden text-xs text-muted-foreground md:inline">Enter to send · Shift+Enter for a new line</span>
              {running && <Button type="button" variant="outline" onClick={() => cancel(false)}>Stop</Button>}
              <Button type="submit" disabled={!canSend}><ArrowUp size={20} strokeWidth={1.75} />Send</Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </section>
  )
}
