import type { QueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { DeltaEvent, ErrorEvent, FinalPayload } from './streamEvents'

type Handlers = {
  onDelta: (text: DeltaEvent['text']) => void
  onFinal: (answer: FinalPayload) => void
  onError: (detail: ErrorEvent['detail']) => void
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
  if (name !== 'delta' && name !== 'final' && name !== 'error') return false
  const data = lines.filter(line => line.startsWith('data:'))
  let value: unknown
  try {
    if (data.length === 1) value = JSON.parse(data[0].slice(5))
  } catch {
    // Missing and invalid data follow the same event-specific rules below.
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
    if (!signal.aborted) handlers.onError('The answer stopped early')
  } catch (error) {
    if (!signal.aborted && !(error instanceof Error && error.name === 'AbortError')) throw error
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
    reader?.releaseLock()
  }
}
