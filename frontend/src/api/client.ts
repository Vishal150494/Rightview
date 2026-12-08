import type { paths } from './schema'

type HealthResponse = paths['/api/health']['get']['responses'][200]['content']['application/json']

export async function getHealth(): Promise<string> {
  const response = await fetch('/api/health', { credentials: 'same-origin' })
  if (!response.ok) throw new Error('Health request failed')

  const body: HealthResponse = await response.json()
  if (typeof body !== 'object' || body === null || !('status' in body) ||
      typeof body.status !== 'string') {
    throw new Error('Invalid health response')
  }
  return body.status
}
