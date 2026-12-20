import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from './api/client'
import { CONNECTION_LOST, askStream } from './api/stream'
import type { FinalPayload } from './api/streamEvents'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'
import { Card, CardContent } from './components/ui/card'
import { ArrowUp, FileText, Lock, MessageSquare, Plus, ShieldCheck, TriangleAlert } from 'lucide-react'
import lightMap from './assets/illustrations/access-map-light.svg?no-inline'
import darkMap from './assets/illustrations/access-map-dark.svg?no-inline'

type Turn = {
  question: string
  text: string
  status: 'running' | 'stopped' | 'answered' | 'error'
  progress?: string
  sources?: FinalPayload['sources']
}

function Answer({ turn }: { turn: Turn }) {
  if (turn.status === 'error') {
    return <div data-status={turn.status}><Alert variant="destructive"><TriangleAlert size={20} strokeWidth={1.75} /><AlertDescription>{turn.text}</AlertDescription></Alert></div>
  }
  const provisional = turn.status !== 'answered'
  return (
    <div data-status={turn.status} className={provisional ? 'text-muted-foreground' : turn.sources?.length ? 'rounded-[14px] border bg-card px-[18px] py-4 text-foreground shadow-card' : 'rounded-[14px] border border-dashed border-input bg-muted p-4 text-foreground'}>
      {provisional && <p className={turn.status === 'stopped' ? 'mb-2 text-xs font-semibold uppercase text-warning-foreground' : 'mb-2 text-xs font-medium'}>{turn.status === 'running' && <span className="mr-2 inline-flex gap-1">{[0, 1, 2].map(i => <span key={i} className="size-[7px] rounded-full bg-accent motion-safe:animate-pulse" />)}</span>}
        {turn.status === 'running' ? turn.progress : 'Stopped (not a final answer)'}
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

export default function Chat() {
  const cache = useQueryClient()
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const active = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const history = useRef<HTMLOListElement>(null)
  const follow = useRef(true)
  const running = turns.at(-1)?.status === 'running'
  const canSend = !running && !!draft.trim() && draft.length <= 500

  useEffect(() => {
    const onScroll = () => {
      const root = document.scrollingElement
      if (root) follow.current = root.scrollHeight - root.scrollTop - root.clientHeight < 64
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => { window.removeEventListener('scroll', onScroll); active.current?.abort() }
  }, [])
  useLayoutEffect(() => {
    if (follow.current) history.current?.lastElementChild?.scrollIntoView?.({ block: 'nearest' })
  }, [turns])

  function updateLast(change: (turn: Turn) => Turn) {
    setTurns(previous => [...previous.slice(0, -1), change(previous.at(-1)!)])
  }

  function cancel(clear: boolean) {
    active.current?.abort()
    active.current = null
    if (clear) {
      setTurns([])
      setDraft('')
      follow.current = true
    } else {
      updateLast(turn => ({ ...turn, status: 'stopped' }))
    }
    input.current?.focus({ preventScroll: true })
  }

  async function send() {
    if (!canSend || active.current) return
    const controller = new AbortController()
    active.current = controller
    const question = draft.trim()
    setDraft('')
    setTurns(previous => [...previous, { question, text: '', status: 'running', progress: 'Sending…' }])

    function fail(detail: string) {
      updateLast(() => ({ question, text: detail, status: 'error' }))
    }

    try {
      await askStream(cache, question, controller.signal, {
        onQueued: ahead => updateLast(turn => ({
          ...turn,
          progress: `Waiting for ${ahead} earlier ${ahead === 1 ? 'question' : 'questions'}…`,
        })),
        onStarted: () => updateLast(turn => ({ ...turn, progress: 'Reading your documents…' })),
        onDelta: text => updateLast(turn => ({ ...turn, text: turn.text + text, progress: 'Checking access…' })),
        onFinal: result => updateLast(() => ({
          question, status: 'answered', text: result.answer,
          sources: result.refused ? [] : result.sources,
        })),
        onError: fail,
      })
    } catch (error) {
      if (!controller.signal.aborted) fail(error instanceof ApiError ? error.detail : CONNECTION_LOST)
    } finally {
      if (active.current === controller) {
        active.current = null
        setTurns(previous => previous.at(-1)?.status === 'running'
          ? [...previous.slice(0, -1), { ...previous.at(-1)!, status: 'stopped' }]
          : previous)
        input.current?.focus({ preventScroll: true })
      }
    }
  }

  return (
    <section className="mx-auto max-w-[760px] space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[28px] leading-9 font-semibold">Ask your documents</h1><span className="rounded-full bg-secondary px-3 py-1 text-xs text-secondary-foreground"><ShieldCheck className="mr-1 inline" size={16} strokeWidth={1.75} />Access checked on every answer</span>
        <Button variant="outline" onClick={() => cancel(true)}><Plus size={20} strokeWidth={1.75} />New chat</Button>
      </div>
      {!turns.length && <div className="mx-auto space-y-4 text-center">
        <img src={lightMap} alt="" className="mx-auto max-w-[560px] w-full dark:hidden" /><img src={darkMap} alt="" className="mx-auto hidden max-w-[560px] w-full dark:block" />
        <div className="flex justify-center gap-4 text-sm"><span className="inline-flex items-center gap-2"><span className="size-3 rounded-sm bg-primary" />Lit: you can read</span><span className="inline-flex items-center gap-2"><span className="size-3 rounded-sm border border-dashed border-input" />Dark: locked for you</span></div>
        <p className="text-[40px] leading-[48px] font-semibold">Ask about any document you can see</p>
      <p className="text-sm leading-6 text-muted-foreground">
        Each question is answered on its own. New chat clears this page.
        The restricted audit log keeps questions. Answers aren't saved.
      </p><p className="text-xs font-semibold uppercase tracking-[0.06em] text-subtle-foreground">Try asking</p>
      {['How many earned leave days do I get per year?', 'What was my net pay in November?', 'What is the daily meal limit when travelling?'].map(question => <button key={question} type="button" onClick={() => { setDraft(question); input.current?.focus() }} className="mx-auto flex min-h-11 w-full max-w-[520px] items-center gap-3 rounded-[14px] border bg-card px-4 text-left shadow-card"><MessageSquare size={20} strokeWidth={1.75} className="text-primary" />{question}</button>)}
      </div>}
      <ol ref={history} className="space-y-6 [overflow-wrap:anywhere] empty:hidden">
        {turns.map((turn, index) => (
          <li key={index} className="space-y-3">
            <h2 className="ml-auto w-fit max-w-[80%] whitespace-pre-wrap rounded-[14px_14px_4px_14px] bg-brand-navy px-4 py-2 text-base leading-[26px] text-white dark:bg-[#1C2E4A]">
              {turn.question}
            </h2>
            <div aria-live="polite"><Answer turn={turn} /></div>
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
