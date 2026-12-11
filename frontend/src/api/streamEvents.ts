import type { components } from './schema'

// D40: SSE delta and error payloads are not described by OpenAPI.
export type DeltaEvent = { text: string }
export type ErrorEvent = { detail: string }
export type FinalPayload = components['schemas']['Answer']
