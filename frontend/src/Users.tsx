import { useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Ellipsis, UserPlus } from 'lucide-react'
import { Dialog } from '@base-ui/react/dialog'
import { Menu } from '@base-ui/react/menu'
import { api, ApiError, sessionKey, type Identity } from './api/client'
import type { components } from './api/schema'
import { Button } from './components/ui/button'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import { dialogPopup } from './folderPeople'

type User = components['schemas']['AccessUser']
type Action = { kind: 'reset' | 'remove', user: User } | { kind: 'add' }

const usernamePattern = /^(?!.*\.\.)[a-z0-9][a-z0-9_.-]{1,31}$/
const menuItem = 'flex min-h-11 cursor-default items-center rounded-lg px-3 outline-none data-highlighted:bg-muted'
const check = 'flex min-h-11 min-w-0 items-center gap-2 [overflow-wrap:anywhere]'

function message(error: unknown) {
  return error instanceof ApiError ? error.detail : 'Request failed'
}

// Client checks only explain the rules early; the server checks them again.
function passwordProblem(password: string, confirm: string) {
  if (password.length < 12) return 'Use at least 12 characters.'
  if (password !== confirm) return 'The passwords do not match.'
  return ''
}

function PasswordFields({ prefix, password, confirm, setPassword, setConfirm }: {
  prefix: string, password: string, confirm: string, setPassword: (value: string) => void, setConfirm: (value: string) => void,
}) {
  return <>
    <div className="space-y-1"><Label htmlFor={prefix + '-password'}>{prefix === 'add' ? 'Starting password' : 'New password'}</Label>
      <Input id={prefix + '-password'} type="password" autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} />
      <p className="text-sm text-subtle-foreground">At least 12 characters.</p></div>
    <div className="space-y-1"><Label htmlFor={prefix + '-confirm'}>Confirm password</Label>
      <Input id={prefix + '-confirm'} type="password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} /></div>
  </>
}

function AddUser({ roles, done }: { roles: string[], done: (text: string) => Promise<void> }) {
  const cache = useQueryClient()
  const [username, setUsername] = useState('')
  const [fullName, setFullName] = useState('')
  const [chosen, setChosen] = useState<string[]>([])
  const [other, setOther] = useState('')
  const [folder, setFolder] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const allRoles = [...chosen, ...other.split(',').map(role => role.trim()).filter(Boolean)]
  async function save() {
    const problem = !usernamePattern.test(username) ? 'Usernames use 2 to 32 lowercase letters, digits, _, . or -, start with a letter or digit and have no two dots in a row.'
      : !allRoles.length ? 'Choose at least one role.' : passwordProblem(password, confirm)
    setError(problem)
    if (problem || busy) return
    setBusy(true)
    try {
      await api(cache, '/api/admin/users', 'POST', { username, full_name: fullName, roles: [...new Set(allRoles)], employee_folder: folder.trim() || null, password })
      await done(`Added ${username}.`)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return <>
    <Dialog.Title className="font-semibold">Add user</Dialog.Title>
    <div className="space-y-1"><Label htmlFor="add-username">Username</Label>
      <Input id="add-username" autoComplete="off" value={username} onChange={e => setUsername(e.target.value)} />
      <p className="text-sm text-subtle-foreground">2 to 32 lowercase letters, digits, _, . or -, starting with a letter or digit.</p></div>
    <div className="space-y-1"><Label htmlFor="add-full-name">Full name</Label>
      <Input id="add-full-name" autoComplete="off" value={fullName} onChange={e => setFullName(e.target.value)} /></div>
    <fieldset className="min-w-0 space-y-1"><legend className="font-semibold">Roles</legend>
      {roles.map(role => <label key={role} className={check}><input type="checkbox" className="size-4 shrink-0" checked={chosen.includes(role)}
        onChange={e => setChosen(e.target.checked ? [...chosen, role] : chosen.filter(item => item !== role))} />{role}</label>)}
      <Label htmlFor="add-other-role">Other role</Label>
      <Input id="add-other-role" autoComplete="off" value={other} onChange={e => setOther(e.target.value)} />
    </fieldset>
    <div className="space-y-1"><Label htmlFor="add-folder">Employee folder (optional)</Label>
      <div className="flex min-w-0 items-center gap-1"><span className="shrink-0 font-mono text-sm text-subtle-foreground">HR/Payslips/</span>
        <Input id="add-folder" autoComplete="off" placeholder="Kiran" value={folder} onChange={e => setFolder(e.target.value)} /></div></div>
    <PasswordFields prefix="add" password={password} confirm={confirm} setPassword={setPassword} setConfirm={setConfirm} />
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button disabled={busy} onClick={() => void save()}>Add user</Button></div>
  </>
}

function ResetPassword({ user, done }: { user: User, done: (text: string) => Promise<void> }) {
  const cache = useQueryClient()
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function save() {
    const problem = passwordProblem(password, confirm)
    setError(problem)
    if (problem || busy) return
    setBusy(true)
    try {
      await api(cache, '/api/admin/users/{username}/password', 'POST', { username: user.username }, { password })
      await done(`Password reset for ${user.username}. They were signed out.`)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return <>
    <Dialog.Title className="font-semibold">Reset password for {user.username}</Dialog.Title>
    <PasswordFields prefix="reset" password={password} confirm={confirm} setPassword={setPassword} setConfirm={setConfirm} />
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button disabled={busy} onClick={() => void save()}>Reset password</Button></div>
  </>
}

function RemoveUser({ user, done }: { user: User, done: (text: string) => Promise<void> }) {
  const cache = useQueryClient()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function remove() {
    setBusy(true)
    setError('')
    try {
      await api(cache, '/api/admin/users/{username}', 'DELETE', { username: user.username })
      await done(`Removed ${user.username}.`)
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return <>
    <Dialog.Title className="font-semibold">Remove {user.username}?</Dialog.Title>
    <p>{user.username} is signed out at once and can no longer log in. Their uploaded files, folders and audit entries stay.</p>
    <p className="text-sm text-subtle-foreground">They also leave the read and add lists of folders created in the app and are removed from file overrides that name them. Remove any grants in config/folder_rules.yaml that name them and reload. If they are the last holder of a custom role named in a folder rule or file override, change that grant before removing them.</p>
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button variant="destructive" disabled={busy} onClick={() => void remove()}>Remove {user.username}</Button></div>
  </>
}

function UserActions({ user, open, self }: { user: User, open: (action: Action) => void, self: boolean }) {
  const trigger = useRef<HTMLButtonElement>(null)
  return <Menu.Root>
    <Menu.Trigger ref={trigger} aria-label={'Actions for ' + user.username} render={<Button variant="ghost" size="icon" />}><Ellipsis aria-hidden="true" /></Menu.Trigger>
    <Menu.Portal>
      <Menu.Positioner align="end" sideOffset={4} collisionPadding={8} className="z-40">
        <Menu.Popup className="min-w-40 rounded-[14px] border bg-card p-1 text-sm text-card-foreground shadow-card outline-none">
          <Menu.Item className={menuItem} onClick={() => open({ kind: 'reset', user })}>Reset password</Menu.Item>
          {!self && <Menu.Item className={menuItem + ' text-destructive'} onClick={() => open({ kind: 'remove', user })}>Remove user</Menu.Item>}
        </Menu.Popup>
      </Menu.Positioner>
    </Menu.Portal>
  </Menu.Root>
}

export default function Users() {
  const cache = useQueryClient()
  const me = cache.getQueryData<Identity>(sessionKey)?.username
  const page = useQuery({
    queryKey: ['admin', 'users'], queryFn: () => api(cache, '/api/admin/users'), retry: false,
  })
  const [action, setAction] = useState<Action | null>(null)
  const [notice, setNotice] = useState('')
  async function done(text: string) {
    setAction(null)
    setNotice(text)
    await Promise.all(['users', 'map', 'status'].map(key => cache.invalidateQueries({ queryKey: ['admin', key] })))
  }

  return <section className="min-w-0 space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div><h1 className="text-[28px] leading-9 font-semibold">Users</h1>
        <p className="text-[15px] text-muted-foreground">Add and remove accounts and reset passwords. Passwords are never shown.</p></div>
      <Button onClick={() => { setNotice(''); setAction({ kind: 'add' }) }}><UserPlus aria-hidden="true" /> Add user</Button>
    </header>
    {notice && <p role="status">{notice}</p>}
    {page.isError && <p role="alert">{message(page.error)}</p>}
    {page.isPending && <p role="status">Loading users…</p>}
    {page.data && <div role="table" aria-label="Users" className="overflow-x-auto rounded-[14px] border bg-card text-sm shadow-card">
      <div role="row" className="hidden grid-cols-[1fr_1fr_1fr_44px] gap-4 bg-muted px-[14px] py-3 text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground sm:grid">
        <span role="columnheader">Username</span><span role="columnheader">Roles</span><span role="columnheader">Employee folder</span><span role="columnheader"><span className="sr-only">Actions</span></span>
      </div>
      {page.data.users.map(user => <div role="row" key={user.username}
        className="grid min-w-0 grid-cols-[minmax(0,1fr)_44px] gap-2 border-t px-[14px] py-3 sm:grid-cols-[1fr_1fr_1fr_44px] sm:gap-4 [overflow-wrap:anywhere]">
        <div role="cell" className="col-start-1"><span className="font-medium sm:hidden">Username: </span><span aria-hidden="true" className="mr-2 inline-grid size-9 place-items-center rounded-full bg-secondary font-semibold text-secondary-foreground">{user.username.slice(0, 2).toUpperCase()}</span>{user.username}{user.full_name && <span className="block text-subtle-foreground">{user.full_name}</span>}</div>
        <div role="cell" className="col-start-1 sm:col-start-auto"><span className="font-medium sm:hidden">Roles: </span>{user.roles.map(role => <span key={role} className="mr-1 inline-flex h-6 items-center rounded-full bg-secondary px-2 text-xs font-medium text-secondary-foreground">{role}</span>)}</div>
        <div role="cell" className="col-start-1 sm:col-start-auto"><span className="font-medium sm:hidden">Employee folder: </span><span className="font-mono">{user.employee_folder ?? '—'}</span></div>
        <div role="cell" className="col-start-2 row-start-1 sm:col-start-4"><UserActions user={user} self={user.username === me} open={next => { setNotice(''); setAction(next) }} /></div>
      </div>)}
    </div>}
    <Dialog.Root open={action !== null} onOpenChange={open => { if (!open) setAction(null) }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Popup className={dialogPopup}>
          {action?.kind === 'add' && page.data && <AddUser roles={page.data.roles} done={done} />}
          {action?.kind === 'reset' && <ResetPassword user={action.user} done={done} />}
          {action?.kind === 'remove' && <RemoveUser user={action.user} done={done} />}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  </section>
}
