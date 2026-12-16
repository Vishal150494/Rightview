import { useState } from 'react'
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BrowserRouter, Link, Navigate, Outlet, Route, Routes } from 'react-router'
import { api, ApiError, getHealth, sessionKey } from './api/client'
import Access from './Access'
import Audit from './Audit'
import LeakReport from './LeakReport'
import Users from './Users'
import { Button } from './components/ui/button'
import Chat from './Chat'
import Login from './Login'
import Upload from './Upload'

function Layout({ username, admin, canUpload }: { username: string, admin: boolean, canUpload: boolean }) {
  const cache = useQueryClient()
  const logout = useMutation({
    networkMode: 'always',
    mutationFn: () => api(cache, '/api/logout', 'POST'),
    onSettled: () => { cache.setQueryData(sessionKey, null) },
  })
  const health = useQuery({ queryKey: ['health'], queryFn: () => getHealth(cache), retry: false, networkMode: 'always' })
  const status = health.isPending ? 'checking' : health.isError ? 'unavailable' : health.data
  const width = admin ? 'max-w-6xl' : 'max-w-4xl'

  return (
    <div className="flex min-h-svh flex-col bg-neutral-50">
      <header className="border-b bg-white">
        <div className={`mx-auto flex ${width} flex-wrap items-center gap-3 px-4 py-3 sm:px-8`}>
          <Link to={admin ? '/admin' : '/'} className="text-xl font-semibold tracking-tight">Rightview</Link>
          {admin && <nav aria-label="Admin" className="flex gap-3 text-sm">
            <Link to="/admin" className="underline">Access</Link>
            <Link to="/admin/users" className="underline">Users</Link>
            <Link to="/admin/audit" className="underline">Audit</Link>
            <Link to="/admin/leaks" className="underline">Leak report</Link>
          </nav>}
          {!admin && <nav aria-label="Main" className="flex gap-3 text-sm"><Link to="/" className="underline">Chat</Link>{canUpload && <Link to="/upload" className="underline">Upload</Link>}</nav>}
          <span className="ml-auto truncate text-sm">{username}</span>
          <Button variant="outline" disabled={logout.isPending} onClick={() => logout.mutate()}>
            Logout
          </Button>
        </div>
      </header>
      <main className={`mx-auto w-full min-w-0 ${width} flex-1 px-4 py-8 sm:p-8`}><Outlet /></main>
      <footer role="status" className={`mx-auto w-full ${width} px-4 py-5 text-xs text-neutral-600 sm:px-8`}>
        Server status: {status}
      </footer>
    </div>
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
  const folders = useQuery({ queryKey: ['upload', 'folders', session.data?.username], queryFn: () => api(cache, '/api/upload/folders'), enabled: !!session.data && !session.data.roles.includes('Admin'), retry: false })
  if (session.isPending) return <p role="status">Loading Rightview…</p>
  const identity = session.data
  const admin = identity?.roles.includes('Admin') ?? false
  const home = admin ? '/admin' : '/'
  const notFound = <><h1>Page not found</h1><Link className="underline" to={home}>Back home</Link></>

  return (
    <Routes>
      <Route path="/login" element={identity ? <Navigate to={home} replace /> : <Login />} />
      <Route element={identity ? <Layout username={identity.username} admin={admin} canUpload={!!folders.data?.length} /> : <Navigate to="/login" replace />}>
        <Route index element={admin ? <Navigate to="/admin" replace /> : <Chat />} />
        <Route path="upload" element={admin ? <Navigate to="/admin" replace /> : folders.isPending ? <p>Loading…</p> : folders.data?.length ? <Upload folders={folders.data} /> : notFound} />
        {admin && <Route path="admin" element={<Access />} />}
        {admin && <Route path="admin/users" element={<Users />} />}
        {admin && <Route path="admin/audit" element={<Audit />} />}
        {admin && <Route path="admin/leaks" element={<LeakReport />} />}
        <Route path="*" element={notFound} />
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
