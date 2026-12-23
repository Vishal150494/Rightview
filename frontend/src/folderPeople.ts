import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api/client'

export type FolderPeople = { readers: string[], everyone: boolean, adders: string[] }

export const dialogPopup = 'fixed bottom-3 left-1/2 z-50 max-h-[calc(100dvh-1.5rem)] w-[calc(100%-1.5rem)] max-w-lg -translate-x-1/2 md:bottom-auto md:top-1/2 md:-translate-y-1/2 space-y-3 overflow-y-auto rounded-[14px] border bg-card p-4 shadow-card [overflow-wrap:anywhere]'

/** Accounts a top-level folder can name as readers or adders (the server checks every name). */
export function usePeople(enabled: boolean) {
  const cache = useQueryClient()
  return useQuery({ queryKey: ['upload', 'people'], queryFn: () => api(cache, '/api/upload/people'), enabled, retry: false })
}
