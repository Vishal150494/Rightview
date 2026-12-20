import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api/client'

export default function Users() {
  const cache = useQueryClient()
  const map = useQuery({
    queryKey: ['admin', 'map'], queryFn: () => api(cache, '/api/admin/access-map'), retry: false,
  })

  return <section className="min-w-0 space-y-5">
    <h1 className="text-[28px] leading-9 font-semibold">Users</h1>
    <p className="text-[15px] text-muted-foreground">Accounts are created by the setup script for now.</p>
    {map.isError && <p role="alert">{map.error instanceof ApiError ? map.error.detail : 'Unable to load users'}</p>}
    {map.isPending && <p>Loading users…</p>}
    {map.data && <div role="table" aria-label="Users" className="overflow-x-auto rounded-[14px] border bg-card text-sm shadow-card">
      <div role="row" className="hidden grid-cols-3 gap-4 bg-muted px-[14px] py-3 text-xs leading-4 font-semibold uppercase tracking-[0.06em] text-subtle-foreground sm:grid">
        <span role="columnheader">Username</span><span role="columnheader">Roles</span><span role="columnheader">Employee folder</span>
      </div>
      {map.data.users.map(user => <div role="row" key={user.username}
        className="grid min-w-0 gap-2 border-t px-[14px] py-3 sm:grid-cols-3 sm:gap-4 [overflow-wrap:anywhere]">
        <div role="cell"><span className="font-medium sm:hidden">Username: </span><span aria-hidden="true" className="mr-2 inline-grid size-9 place-items-center rounded-full bg-secondary font-semibold text-secondary-foreground">{user.username.slice(0, 2).toUpperCase()}</span>{user.username}</div>
        <div role="cell"><span className="font-medium sm:hidden">Roles: </span>{user.roles.map(role => <span key={role} className="mr-1 inline-flex h-6 items-center rounded-full bg-secondary px-2 text-xs font-medium text-secondary-foreground">{role}</span>)}</div>
        <div role="cell"><span className="font-medium sm:hidden">Employee folder: </span><span className="font-mono">{user.employee_folder ?? '—'}</span></div>
      </div>)}
    </div>}
  </section>
}
