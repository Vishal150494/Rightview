import { lazy, Suspense, useEffect, useState } from 'react'
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BrowserRouter, Link, NavLink, Navigate, Outlet, Route, Routes, useLocation } from 'react-router'
import { api, ApiError, getHealth, sessionKey } from './api/client'
import Chat from './Chat'
import { ChangePassword } from './ChangePassword'
import Login from './Login'
import { UploadLoading, UploadLoadError } from './UploadStatus'
import { Dialog } from '@base-ui/react/dialog'
import { KeyRound, LogOut, Menu, MessageSquare, Moon, PanelLeft, ScrollText, ShieldCheck, Sun, Upload as UploadIcon, Users as UsersIcon, X } from 'lucide-react'
import mark from './assets/brand/rightview-mark.svg?no-inline'

// Admin pages and Uploads load on demand so the first page stays small.
const Access = lazy(() => import('./Access'))
const Audit = lazy(() => import('./Audit'))
const LeakReport = lazy(() => import('./LeakReport'))
const Users = lazy(() => import('./Users'))
const Upload = lazy(() => import('./Upload'))

function Layout({ username, roles, admin, canUpload }: { username: string, roles: string[], admin: boolean, canUpload: boolean }) {
  const cache = useQueryClient()
  const location = useLocation()
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('rightview-rail') === 'collapsed')
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const [open, setOpen] = useState(false)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [passwordNotice, setPasswordNotice] = useState(false)
  const [narrow, setNarrow] = useState(() => window.innerWidth < 768)
  useEffect(() => {
    const resize = () => setNarrow(window.innerWidth < 768)
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  const logout = useMutation({
    networkMode: 'always', mutationFn: () => api(cache, '/api/logout', 'POST'),
    onSettled: () => { cache.setQueryData(sessionKey, null) },
  })
  const health = useQuery({ queryKey: ['health'], queryFn: () => getHealth(cache), retry: false, networkMode: 'always' })
  const status = health.isPending ? 'checking' : health.isError ? 'unavailable' : health.data
  const items = admin
    ? [{ to: '/admin', name: 'Access', Icon: KeyRound }, { to: '/admin/users', name: 'Users', Icon: UsersIcon }, { to: '/admin/audit', name: 'Audit', Icon: ScrollText }, { to: '/admin/leaks', name: 'Leak report', Icon: ShieldCheck }]
    : [{ to: '/', name: 'Chat', Icon: MessageSquare }, ...(canUpload ? [{ to: '/upload', name: 'Uploads', Icon: UploadIcon }] : [])]
  const title = items.find(item => item.to === location.pathname)?.name ?? 'Page not found'
  function toggleTheme() {
    const next = !dark
    setDark(next)
    document.documentElement.classList.toggle('dark', next)
    localStorage.setItem('rightview-theme', next ? 'dark' : 'light')
  }
  function toggleRail() {
    const next = !collapsed
    setCollapsed(next)
    localStorage.setItem('rightview-rail', next ? 'collapsed' : 'expanded')
  }
  const iconProps = { size: 20, strokeWidth: 1.75 }
  function rail(drawer: boolean) {
    const small = collapsed && !drawer
    return <div className={`flex h-full flex-col overflow-y-auto bg-sidebar text-sidebar-foreground ${drawer ? 'w-[300px]' : small ? 'w-[72px]' : 'w-[248px]'}`}>
      <div className={`flex min-h-16 items-center gap-2 px-3 ${small ? 'flex-col py-2' : ''}`}>
        <Link to={admin ? '/admin' : '/'} onClick={() => setOpen(false)} className="flex min-h-11 items-center gap-2" aria-label="Rightview home">
          <img src={mark} alt="" className="size-8" />{!small && <span className="text-lg font-semibold">Rightview</span>}
        </Link>
        <button type="button" className="ml-auto grid size-11 place-items-center rounded-lg hover:bg-sidebar-accent" aria-label={drawer ? 'Close menu' : small ? 'Expand sidebar' : 'Collapse sidebar'} title={drawer ? undefined : small ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={drawer ? undefined : !small} onClick={drawer ? () => setOpen(false) : toggleRail}>
          {drawer ? <X {...iconProps} /> : <PanelLeft {...iconProps} />}
        </button>
      </div>
      <nav aria-label={admin ? 'Admin' : 'Main'} className="space-y-1 px-3">
        {items.map(({ to, name, Icon }) => <NavLink key={to} to={to} end aria-label={name} title={small ? name : undefined} onClick={() => setOpen(false)} className={({ isActive }) => `flex min-h-11 items-center gap-3 rounded-[10px] px-3 text-[15px] font-medium ${isActive ? 'bg-sidebar-accent text-sidebar-accent-foreground shadow-[inset_3px_0_var(--sidebar-primary)]' : ''}`}>
          {({ isActive }) => <><Icon {...iconProps} className={isActive ? 'text-sidebar-primary' : ''} />{!small && name}</>}
        </NavLink>)}
      </nav>
      <div className="mt-auto border-t border-sidebar-border p-3">
        <div className="flex min-h-11 items-center gap-3 px-1">
          <span className="grid size-9 shrink-0 place-items-center rounded-full bg-sidebar-accent font-semibold">{username.slice(0, 2).toUpperCase()}</span>
          {!small && <div className="min-w-0"><div className="truncate font-semibold">{username}</div><div className="text-sm text-sidebar-muted">{roles[0] || 'Employee'}</div></div>}
        </div>
        <button type="button" onClick={toggleTheme} aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'} title={small ? (dark ? 'Switch to light theme' : 'Switch to dark theme') : undefined} className="mt-2 flex min-h-11 w-full items-center gap-3 rounded-lg px-3 hover:bg-sidebar-accent">{dark ? <Sun {...iconProps} /> : <Moon {...iconProps} />}{!small && (dark ? 'Light theme' : 'Dark theme')}</button>
        <button type="button" onClick={() => { setOpen(false); setPasswordNotice(false); setPasswordOpen(true) }} aria-label="Change password" title={small ? 'Change password' : undefined} className="flex min-h-11 w-full items-center gap-3 rounded-lg px-3 hover:bg-sidebar-accent"><KeyRound {...iconProps} />{!small && 'Change password'}</button>
        <button type="button" disabled={logout.isPending} onClick={() => logout.mutate()} aria-label="Log out" title={small ? 'Log out' : undefined} className="flex min-h-11 w-full items-center gap-3 rounded-lg px-3 hover:bg-sidebar-accent"><LogOut {...iconProps} />{!small && 'Log out'}</button>
        <div role="status" className={`${small ? 'sr-only' : 'flex'} items-center gap-2 px-1 pt-2 text-xs text-sidebar-muted`}><span aria-hidden="true" className={`size-2 rounded-full ${status === 'ok' ? 'bg-success' : status === 'unavailable' ? 'bg-destructive' : 'bg-sidebar-muted'}`} />Server status: {status}</div>
      </div>
    </div>
  }
  return <div className="flex min-h-svh bg-background">
    {!narrow && <aside className="sticky top-0 h-svh shrink-0 self-start">{rail(false)}</aside>}
    <div className="min-w-0 flex-1">
      {narrow && <Dialog.Root open={open} onOpenChange={setOpen}>
        <div className="flex h-14 items-center gap-2 border-b px-2"><Dialog.Trigger aria-label="Open menu" aria-expanded={open} className="grid size-11 place-items-center"><Menu {...iconProps} /></Dialog.Trigger><img src={mark} alt="" className="size-8" /><span className="font-semibold">{title}</span><div id="upload-mobile-actions" className="ml-auto" /></div>
        <Dialog.Portal><Dialog.Backdrop className="fixed inset-0 z-40 bg-black/50" /><Dialog.Popup className="fixed inset-y-0 left-0 z-50 outline-none"><Dialog.Title className="sr-only">Navigation</Dialog.Title>{rail(true)}</Dialog.Popup></Dialog.Portal>
      </Dialog.Root>}
      <main className={`mx-auto w-full min-w-0 px-4 py-4 md:px-8 md:py-7 ${location.pathname === '/' ? 'max-w-[760px]' : 'max-w-[1200px]'}`}>{passwordNotice && <p role="status" className="mb-3 rounded-lg bg-success-soft px-3 py-2 text-success">Password changed. Your other sessions were signed out.</p>}
        {!admin && !logout.isPending && <Chat key={username} username={username} visible={location.pathname === '/'} />}
        <Suspense fallback={<p role="status">Loading…</p>}><Outlet /></Suspense>
      </main>
    </div>
    <ChangePassword open={passwordOpen} onOpenChange={setPasswordOpen} onChanged={() => setPasswordNotice(true)} />
  </div>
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
  const notFound = <><h1>Page not found</h1><Link className="inline-flex min-h-11 items-center underline" to={home}>Back home</Link></>

  return (
    <Routes>
      <Route path="/login" element={identity ? <Navigate to={home} replace /> : <Login />} />
      <Route element={identity ? <Layout username={identity.username} roles={identity.roles} admin={admin} canUpload={!!folders.data?.length} /> : <Navigate to="/login" replace />}>
        <Route index element={admin ? <Navigate to="/admin" replace /> : null} />
        <Route path="upload" element={admin ? <Navigate to="/admin" replace /> : folders.isPending ? <UploadLoading /> : folders.isError && !folders.data ? <UploadLoadError retry={() => { void folders.refetch() }} /> : folders.data?.length ? <Upload folders={folders.data} stale={folders.isError} /> : notFound} />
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
  useEffect(() => {
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload()
    }
    window.addEventListener('pageshow', restore)
    return () => window.removeEventListener('pageshow', restore)
  }, [])
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter><SessionRoutes /></BrowserRouter>
    </QueryClientProvider>
  )
}
