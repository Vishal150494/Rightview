import type { QueryClient } from '@tanstack/react-query'
import type { components, paths } from './schema'

export type Identity = components['schemas']['Identity']
export const sessionKey = ['identity'] as const

export class ApiError extends Error {
  status: number
  detail: string
  code?: string

  constructor(status: number, detail: string, code?: string) {
    super(detail)
    this.status = status
    this.detail = detail
    this.code = code
  }
}

type Method = 'get' | 'post' | 'put' | 'patch' | 'delete'
type Available<P extends keyof paths> = { [M in Method]: paths[P][M] extends undefined ? never : M }[Method]
type Operation<P extends keyof paths, M extends Available<P>> = NonNullable<paths[P][M]>
type PathArgs<O> = O extends { parameters: { path: infer Params } } ? [params: Params] : []
type BodyArgs<O> = O extends { requestBody: { content: { 'application/json': infer Body } } }
  ? [body: Body, signal?: AbortSignal] : O extends { requestBody?: { content: { 'application/json': infer Body } } }
    ? [body?: Body, signal?: AbortSignal] : [body?: undefined, signal?: AbortSignal]
type Options<P extends keyof paths> = {
  [M in Available<P>]: M extends 'get'
    ? [method?: 'GET', query?: Operation<P, M> extends { parameters: { query?: infer Q } } ? Q : undefined, signal?: AbortSignal]
    : [method: Uppercase<M>, ...PathArgs<Operation<P, M>>, ...BodyArgs<Operation<P, M>>]
}[Available<P>]
type JsonResult<O> = O extends { responses: { 200: { content: { 'application/json': infer Data } } } } ? Data : Response
type Result<P extends keyof paths> = JsonResult<Operation<P, Available<P>>>

export function api(cache: QueryClient, path: '/api/admin/leak-check', method?: 'GET'): Promise<components['schemas']['LatestLeakRun']>
export function api(cache: QueryClient, path: '/api/admin/leak-check', method: 'POST', body: components['schemas']['LeakCheckBody']): Promise<components['schemas']['LeakRun']>
export function api(cache: QueryClient, path: '/api/admin/users', method?: 'GET'): Promise<components['schemas']['UsersPage']>
export function api(cache: QueryClient, path: '/api/history', method: 'GET', query?: paths['/api/history']['get']['parameters']['query'], signal?: AbortSignal): Promise<components['schemas']['HistoryPage']>
export function api(cache: QueryClient, path: '/api/admin/access-test', method?: 'GET'): Promise<components['schemas']['LatestAccessRun']>
export function api(cache: QueryClient, path: '/api/admin/access-test', method: 'POST'): Promise<components['schemas']['AccessRun']>
export function api<P extends keyof paths>(cache: QueryClient, path: P, ...options: Options<P>): Promise<Result<P>>
export async function api<P extends keyof paths>(
  cache: QueryClient, path: P, ...options: Options<P>
): Promise<Result<P>> {
  const [method = 'GET', first, second, third] = options
  const templated = /\{\w+\}/.test(path)
  let url: string = templated
    ? path.replace(/\{(\w+)\}/g, (_, name: string) => encodeURIComponent(String((first as Record<string, string | number>)[name])))
    : path
  if (method === 'GET' && first) {
    const params = new URLSearchParams()
    for (const [key, value] of Object.entries(first)) if (value != null) params.set(key, String(value))
    url += `?${params}`
  }
  const body = method === 'GET' ? undefined : templated ? second : first
  const signal = (templated ? third : second) as AbortSignal | undefined
  const headers = new Headers()
  const identity = cache.getQueryData<Identity | null>(sessionKey)
  if (method !== 'GET' && path !== '/api/login') {
    if (!identity) throw new ApiError(401, 'Login required')
    headers.set('X-CSRF-Token', identity.csrf_token)
  }
  if (body !== undefined) headers.set('Content-Type', 'application/json')
  const response = await fetch(url, {
    method, credentials: 'same-origin', headers, body: body === undefined ? undefined : JSON.stringify(body), signal,
  })
  if (!response.ok) {
    if (response.status === 401 && cache.getQueryData(sessionKey) === identity) {
      cache.setQueryData(sessionKey, null)
    }
    const error = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof error?.detail === 'string' ? error.detail : 'Request failed', typeof error?.code === 'string' ? error.code : undefined)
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

export async function upload(cache: QueryClient, path: '/api/files' | '/api/files/{file_id}/replace', form: FormData, file_id?: number) {
  const identity = cache.getQueryData<Identity | null>(sessionKey)
  if (!identity) throw new ApiError(401, 'Login required')
  const response = await fetch(path.replace('{file_id}', String(file_id)), { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': identity.csrf_token }, body: form })
  if (!response.ok) {
    if (response.status === 401 && cache.getQueryData(sessionKey) === identity) cache.setQueryData(sessionKey, null)
    const error = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof error?.detail === 'string' ? error.detail : 'Request failed', typeof error?.code === 'string' ? error.code : undefined)
  }
  return response.json() as Promise<components['schemas']['IndexedFile']>
}
