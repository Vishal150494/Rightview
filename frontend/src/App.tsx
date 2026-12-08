import { useState } from 'react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { BrowserRouter, Route, Routes } from 'react-router'
import { getHealth } from './api/client'

function Home() {
  const health = useQuery({ queryKey: ['health'], queryFn: getHealth, retry: false })
  const status = health.isPending ? 'checking' : health.isError ? 'unavailable' : health.data

  return (
    <main className="min-h-svh bg-neutral-50 px-5 py-12 text-neutral-900 sm:py-20">
      <div className="mx-auto max-w-xl rounded-2xl border border-neutral-200 bg-white p-8 shadow-sm sm:p-10">
        <h1 className="text-3xl font-semibold tracking-tight">Rightview</h1>
        <p className="mt-3 text-neutral-600">Answers from documents you may see.</p>
        <p role="status" className="mt-8 border-t border-neutral-200 pt-6 text-sm">
          Server status: {status}
        </p>
        <p className="mt-4 text-sm text-neutral-500">
          Each question is answered on its own. Earlier questions stay on this page until
          New chat clears it. The restricted audit log keeps questions, not answers.
        </p>
      </div>
    </main>
  )
}

export default function App() {
  const [queryClient] = useState(() => new QueryClient())

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<Home />} />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
