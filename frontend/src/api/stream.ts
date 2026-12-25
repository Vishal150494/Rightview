import type { QueryClient } from '@tanstack/react-query'
import { ApiError, api } from './client'
import type { DeltaEvent, ErrorEvent, FinalPayload, QueuedEvent, StartedEvent } from './streamEvents'

type Handlers = {
  onHistoryId?: (id: number) => void
  onQueued?: (ahead: QueuedEvent['ahead']) => void
  onStarted?: () => void
  onDelta: (text: DeltaEvent['text']) => void
  onFinal: (answer: FinalPayload) => void
  onError: (detail: ErrorEvent['detail']) => void
}

export const CONNECTION_LOST = 'Lost connection to Rightview. Try again in a minute.'

function isStarted(value: unknown): value is StartedEvent {
  return !!value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === 0
}

function isAnswer(value: unknown): value is FinalPayload {
  return typeof value === 'object' && value !== null &&
    'answer' in value && typeof value.answer === 'string' &&
    'refused' in value && typeof value.refused === 'boolean' &&
    'sources' in value && Array.isArray(value.sources) &&
    value.sources.every(s => s && typeof s.folder === 'string' && typeof s.name === 'string' &&
      Number.isInteger(s.page) && Number.isInteger(s.file_id))
}

// Return true once a terminal event has been handled.
function dispatch(frame: string, handlers: Handlers) {
  const lines = frame.split(/\r?\n/)
  const name = lines.find(line => line.startsWith('event:'))?.slice(6).trim()
  if (name !== 'queued' && name !== 'started' && name !== 'delta' && name !== 'final' && name !== 'error') return false
  const data = lines.filter(line => line.startsWith('data:'))
  let value: unknown
  try {
    if (data.length === 1) value = JSON.parse(data[0].slice(5))
  } catch {
    // Missing and invalid data follow the same event-specific rules below.
  }
  if (name === 'queued') {
    if (value && typeof value === 'object' && 'ahead' in value &&
        typeof value.ahead === 'number' && Number.isInteger(value.ahead) && value.ahead >= 1) {
      handlers.onQueued?.(value.ahead)
    }
    return false
  }
  if (name === 'started') {
    if (isStarted(value)) handlers.onStarted?.()
    return false
  }
  if (name === 'delta') {
    if (value && typeof value === 'object' && 'text' in value && typeof value.text === 'string') {
      handlers.onDelta(value.text)
    }
    return false
  }
  if (name === 'final' && isAnswer(value)) handlers.onFinal(value)
  else if (name === 'error' && value && typeof value === 'object' &&
           'detail' in value && typeof value.detail === 'string') handlers.onError(value.detail)
  else handlers.onError('Something went wrong')
  return true
}

export async function askStream(cache: QueryClient, question: string, signal: AbortSignal, handlers: Handlers) {
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined
  const cancel = () => { void reader?.cancel().catch(() => {}) }
  try {
    const response = await api(cache, '/api/ask/stream', 'POST', { question }, signal)
    reader = response.body?.getReader()
    const id = Number(response.headers.get('X-History-Id'))
    if (!signal.aborted && Number.isSafeInteger(id) && id > 0) handlers.onHistoryId?.(id)
    signal.addEventListener('abort', cancel)
    const decoder = new TextDecoder()
    let pending = ''
    while (reader && !signal.aborted) {
      const { done, value } = await reader.read()
      if (done) break
      const frames = (pending + decoder.decode(value, { stream: true })).split(/\r?\n\r?\n/)
      pending = frames.pop()!
      for (const frame of frames) {
        if (signal.aborted || dispatch(frame, handlers)) return
      }
    }
    if (!signal.aborted) handlers.onError(CONNECTION_LOST)
  } catch (error) {
    if (signal.aborted) return
    if (error instanceof ApiError) throw error
    handlers.onError(CONNECTION_LOST)
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
    reader?.releaseLock()
  }
}
