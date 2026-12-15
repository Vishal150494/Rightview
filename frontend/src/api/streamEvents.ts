import type { components } from './schema'

// D45: SSE payloads without a generated schema are handwritten here.
export type QueuedEvent = { ahead: number }
export type StartedEvent = Record<string, never>
export type DeltaEvent = { text: string }
export type ErrorEvent = { detail: string }
export type FinalPayload = components['schemas']['Answer']
