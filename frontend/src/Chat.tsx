import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from './api/client'
import { CONNECTION_LOST, askStream } from './api/stream'
import type { FinalPayload } from './api/streamEvents'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'
import { Card, CardContent } from './components/ui/card'

type Turn = {
  question: string
  text: string
  status: 'running' | 'stopped' | 'answered' | 'error'
  progress?: string
  sources?: FinalPayload['sources']
}

function Answer({ turn }: { turn: Turn }) {
  if (turn.status === 'error') {
    return <Alert variant="destructive"><AlertDescription>{turn.text}</AlertDescription></Alert>
  }
  const provisional = turn.status !== 'answered'
  return (
    <div className={provisional ? 'text-muted-foreground' : 'text-foreground'}>
      {provisional && <p className="mb-2 text-xs font-medium">
        {turn.status === 'running' ? turn.progress : 'Stopped (not a final answer)'}
      </p>}
      <p className="whitespace-pre-wrap leading-7">{turn.text}</p>
      {!!turn.sources?.length && (
        <div className="mt-4 border-t pt-3 text-sm">
          <h3 className="font-medium">Sources</h3>
          <ul className="mt-1 space-y-1 text-muted-foreground">
            {turn.sources.map(source => (
              <li key={source.file_id + '-' + source.page}>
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

  useEffect(() => () => { active.current?.abort() }, [])
  useLayoutEffect(() => {
    const list = history.current
    if (list && follow.current) list.scrollTop = list.scrollHeight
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
    <section className="mx-auto max-w-2xl space-y-5">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Ask your documents</h1>
        <Button variant="outline" onClick={() => cancel(true)}>New chat</Button>
      </div>
      <p className="text-sm leading-6 text-muted-foreground">
        Each question is answered on its own. New chat clears this page.
        The restricted audit log keeps questions. Answers aren't saved.
      </p>
      <ol ref={history} className="max-h-[48svh] space-y-6 overflow-y-auto [overflow-wrap:anywhere] empty:hidden"
        onScroll={event => {
          const list = event.currentTarget
          follow.current = list.scrollHeight - list.scrollTop - list.clientHeight < 24
        }}>
        {turns.map((turn, index) => (
          <li key={index} className="space-y-3">
            <h2 className="ml-auto w-fit max-w-[90%] whitespace-pre-wrap rounded-xl bg-muted px-4 py-2">
              {turn.question}
            </h2>
            <div aria-live="polite"><Answer turn={turn} /></div>
          </li>
        ))}
      </ol>
      <Card>
        <CardContent>
          <form onSubmit={event => { event.preventDefault(); void send() }}>
            <label htmlFor="question" className="text-sm font-medium">Your question</label>
            <textarea id="question" ref={input} rows={3} maxLength={500} value={draft}
              aria-describedby="count" placeholder="Ask about a policy or document…"
              className="mt-2 block w-full resize-y rounded-lg border p-3 text-base focus-visible:outline-2"
              onChange={event => setDraft(event.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void send()
                }
              }} />
            <div className="mt-3 flex items-center gap-2">
              <span id="count" className="mr-auto text-xs text-muted-foreground">{draft.length} / 500</span>
              {running && <Button type="button" variant="outline" onClick={() => cancel(false)}>Stop</Button>}
              <Button type="submit" disabled={!canSend}>Send</Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </section>
  )
}
