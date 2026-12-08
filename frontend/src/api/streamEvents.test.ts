import { expect, test } from 'vitest'
import type { DeltaEvent, ErrorEvent, FinalPayload } from './streamEvents'

test('stream event payload types compile', () => {
  const delta: DeltaEvent = { text: 'Draft' }
  const error: ErrorEvent = { detail: 'Unavailable' }
  const final: FinalPayload = { answer: 'Done', refused: false, sources: [] }

  expect([delta.text, error.detail, final.answer]).toEqual([
    'Draft', 'Unavailable', 'Done',
  ])
})
