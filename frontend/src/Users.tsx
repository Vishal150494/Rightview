import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api/client'

export default function Users() {
  const cache = useQueryClient()
  const map = useQuery({
    queryKey: ['admin', 'map'], queryFn: () => api(cache, '/api/admin/access-map'), retry: false,
  })

  return <section className="min-w-0 space-y-5">
    <h1 className="text-2xl font-semibold">Users</h1>
    <p className="text-sm text-muted-foreground">Accounts are created by the setup script for now.</p>
    {map.isError && <p role="alert">{map.error instanceof ApiError ? map.error.detail : 'Unable to load users'}</p>}
    {map.isPending && <p>Loading users…</p>}
    {map.data && <div role="table" aria-label="Users" className="space-y-2 text-sm">
      <div role="row" className="hidden grid-cols-3 gap-4 px-3 font-medium sm:grid">
        <span role="columnheader">Username</span><span role="columnheader">Roles</span><span role="columnheader">Employee folder</span>
      </div>
      {map.data.users.map(user => <div role="row" key={user.username}
        className="grid min-w-0 gap-2 rounded-lg border bg-card p-3 sm:grid-cols-3 sm:gap-4 [overflow-wrap:anywhere]">
        <div role="cell"><span className="font-medium sm:hidden">Username: </span>{user.username}</div>
        <div role="cell"><span className="font-medium sm:hidden">Roles: </span>{user.roles.join(', ')}</div>
        <div role="cell"><span className="font-medium sm:hidden">Employee folder: </span>{user.employee_folder ?? '-'}</div>
      </div>)}
    </div>}
  </section>
}
