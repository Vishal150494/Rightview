import type { QueryClient } from '@tanstack/react-query'
import type { components, paths } from './schema'

export type Identity = components['schemas']['Identity']
export const sessionKey = ['identity'] as const

export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
    this.detail = detail
  }
}

type Operation<P extends keyof paths> = NonNullable<paths[P]['get'] | paths[P]['post']>
type Options<P extends keyof paths> = paths[P]['get'] extends undefined
  ? Operation<P> extends { requestBody: { content: { 'application/json': infer Body } } }
    ? [method: 'POST', body: Body, signal?: AbortSignal]
    : [method: 'POST', body?: undefined, signal?: AbortSignal]
  : [method?: 'GET', body?: undefined, signal?: AbortSignal]
type Result<P extends keyof paths> = Operation<P>['responses'][200]['content'] extends
  { 'application/json': infer Data } ? Data : Response

export async function api<P extends keyof paths>(
  cache: QueryClient, path: P, ...options: Options<P>
): Promise<Result<P>> {
  const [method = 'GET', body, signal] = options
  const headers = new Headers()
  const identity = cache.getQueryData<Identity | null>(sessionKey)
  if (method !== 'GET' && path !== '/api/login') {
    if (!identity) throw new ApiError(401, 'Login required')
    headers.set('X-CSRF-Token', identity.csrf_token)
  }
  if (body !== undefined) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, {
    method, credentials: 'same-origin', headers, body: JSON.stringify(body), signal,
  })
  if (!response.ok) {
    if (response.status === 401 && cache.getQueryData(sessionKey) === identity) {
      cache.setQueryData(sessionKey, null)
    }
    const error = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof error?.detail === 'string' ? error.detail : 'Request failed')
  }
  return path === '/api/ask/stream' ? response as Result<P> : response.json()
}

export async function getHealth(cache: QueryClient) {
  const body = await api(cache, '/api/health')
  if (typeof body !== 'object' || body === null || !('status' in body) ||
      typeof body.status !== 'string') {
    throw new Error('Invalid health response')
  }
  return body.status
}
