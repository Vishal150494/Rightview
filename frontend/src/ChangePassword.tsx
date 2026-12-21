import { useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api/client'
import { Button } from './components/ui/button'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'
import { dialogPopup } from './folderPeople'

/** Change your own password. Your other sessions end; this one stays signed in. */
export function ChangePassword({ open, onOpenChange, onChanged }: {
  open: boolean, onOpenChange: (open: boolean) => void, onChanged: () => void,
}) {
  const cache = useQueryClient()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  function changeOpen(value: boolean) {
    if (!value) { setCurrent(''); setNext(''); setConfirm(''); setError('') }
    onOpenChange(value)
  }
  async function save() {
    // Early hints only; the server checks the same rules.
    const problem = !current ? 'Enter your current password.' : next.length < 12 ? 'Use at least 12 characters.'
      : next !== confirm ? 'The new passwords do not match.' : ''
    setError(problem)
    if (problem || busy) return
    setBusy(true)
    try {
      await api(cache, '/api/me/password', 'POST', { current_password: current, new_password: next })
      changeOpen(false)
      onChanged()
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : 'Request failed')
    } finally {
      setBusy(false)
    }
  }
  return <Dialog.Root open={open} onOpenChange={changeOpen}>
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
      <Dialog.Popup className={dialogPopup + ' text-foreground'}>
        <Dialog.Title className="font-semibold">Change password</Dialog.Title>
        <form className="space-y-3" onSubmit={event => { event.preventDefault(); void save() }}>
          <div className="space-y-1"><Label htmlFor="current-password">Current password</Label>
            <Input id="current-password" type="password" autoComplete="current-password" value={current} onChange={e => setCurrent(e.target.value)} /></div>
          <div className="space-y-1"><Label htmlFor="new-password">New password</Label>
            <Input id="new-password" type="password" autoComplete="new-password" value={next} onChange={e => setNext(e.target.value)} />
            <p className="text-sm text-subtle-foreground">At least 12 characters. Your other sessions will be signed out.</p></div>
          <div className="space-y-1"><Label htmlFor="confirm-password">Confirm new password</Label>
            <Input id="confirm-password" type="password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} /></div>
          {error && <p role="alert" className="text-destructive">{error}</p>}
          <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button type="button" variant="outline" />}>Cancel</Dialog.Close><Button type="submit" disabled={busy}>Change password</Button></div>
        </form>
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>
}
