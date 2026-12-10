import { useState } from 'react'
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BrowserRouter, Link, Navigate, Outlet, Route, Routes } from 'react-router'
import { api, ApiError, getHealth, sessionKey } from './api/client'
import { Button } from './components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from './components/ui/card'
import Login from './Login'

function Layout({ username }: { username: string }) {
  const cache = useQueryClient()
  const logout = useMutation({
    networkMode: 'always',
    mutationFn: () => api(cache, '/api/logout', 'POST'),
    onSettled: () => { cache.setQueryData(sessionKey, null) },
  })
  const health = useQuery({ queryKey: ['health'], queryFn: () => getHealth(cache), retry: false, networkMode: 'always' })
  const status = health.isPending ? 'checking' : health.isError ? 'unavailable' : health.data

  return (
    <div className="flex min-h-svh flex-col bg-neutral-50">
      <header className="border-b bg-white">
        <div className="mx-auto flex max-w-4xl items-center gap-3 px-4 py-3 sm:px-8">
          <Link to="/" className="text-xl font-semibold tracking-tight">Rightview</Link>
          <span className="ml-auto truncate text-sm">{username}</span>
          <Button variant="outline" disabled={logout.isPending} onClick={() => logout.mutate()}>
            Logout
          </Button>
        </div>
      </header>
      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-8 sm:p-8"><Outlet /></main>
      <footer role="status" className="mx-auto w-full max-w-4xl px-4 py-5 text-xs text-neutral-600 sm:px-8">
        Server status: {status}
      </footer>
    </div>
  )
}

function Home() {
  return (
    <Card>
      <CardHeader><CardTitle><h1>Chat comes in the next step</h1></CardTitle></CardHeader>
      <CardContent className="max-w-prose text-sm leading-6 text-neutral-600">
        Each question is answered on its own. Earlier questions stay on this page until
        New chat clears it. The restricted audit log keeps questions, not answers.
      </CardContent>
    </Card>
  )
}

function SessionRoutes() {
  const cache = useQueryClient()
  const session = useQuery({
    queryKey: sessionKey,
    networkMode: 'always',
    staleTime: Infinity,
    retry: false,
    queryFn: async () => {
      try {
        return await api(cache, '/api/me')
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null
        throw error
      }
    },
  })
  if (session.isPending) return <p role="status">Loading Rightview…</p>
  const identity = session.data

  return (
    <Routes>
      <Route path="/login" element={identity ? <Navigate to="/" replace /> : <Login />} />
      <Route element={identity ? <Layout username={identity.username} /> : <Navigate to="/login" replace />}>
        <Route index element={<Home />} />
        <Route path="*" element={<><h1>Page not found</h1><Link className="underline" to="/">Back home</Link></>} />
      </Route>
    </Routes>
  )
}

export default function App() {
  const [queryClient] = useState(() => new QueryClient())
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter><SessionRoutes /></BrowserRouter>
    </QueryClientProvider>
  )
}
