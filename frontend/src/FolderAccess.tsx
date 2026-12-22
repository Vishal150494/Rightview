import { useState } from 'react'
import { Globe } from 'lucide-react'
import { Dialog } from '@base-ui/react/dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from './api/client'
import type { components } from './api/schema'
import { Button } from './components/ui/button'
import { dialogPopup, usePeople, type FolderPeople } from './folderPeople'

type Person = components['schemas']['FolderPerson']

const check = 'flex min-h-11 min-w-0 items-center gap-2 [overflow-wrap:anywhere]'

function toggle(list: string[], name: string, on: boolean) {
  return on ? [...new Set([...list, name])] : list.filter(item => item !== name)
}

function PersonBox({ person, checked, locked, note, disabled, onChange }: {
  person: Person, checked: boolean, locked: boolean, note?: string, disabled?: boolean, onChange: (on: boolean) => void,
}) {
  return <label className={check}>
    <input type="checkbox" className="size-4 shrink-0" checked={checked || locked} disabled={locked || disabled}
      onChange={event => onChange(event.target.checked)} />
    <span><span className="font-medium">{person.username}</span>{person.full_name && <span className="text-subtle-foreground"> · {person.full_name}</span>}{locked && note && <span className="text-subtle-foreground"> ({note})</span>}</span>
  </label>
}

/**
 * Read and add lists for a top-level folder. The creator is always on both lists, and everyone who
 * can add files can also read them (D82): ticking someone under "Who can add files" ticks and locks
 * them under "Who can read it". The server applies the same rule and checks every name.
 */
export function FolderPeoplePicker({ people, creator, value, onChange }: {
  people: Person[], creator: string, value: FolderPeople, onChange: (value: FolderPeople) => void,
}) {
  return <>
    <fieldset className="min-w-0 space-y-1">
      <legend className="font-semibold">Who can read it</legend>
      <div className={'rounded-[14px] border p-2 ' + (value.everyone ? 'border-warning-foreground bg-warning-soft text-warning-foreground' : 'border-border')}>
        <label className={check}>
          <input type="checkbox" className="size-4 shrink-0" checked={value.everyone}
            onChange={event => onChange({ ...value, everyone: event.target.checked })} />
          <Globe aria-hidden="true" className="size-5 shrink-0" /> Everyone in the company
        </label>
        {value.everyone && <p className="text-sm">Everyone in the company will be able to read files in this folder.</p>}
      </div>
      <div className="max-h-48 overflow-y-auto">
        {people.map(person => <PersonBox key={person.username} person={person}
          locked={person.username === creator || value.adders.includes(person.username)}
          note={person.username === creator ? 'creator' : 'can add files'}
          checked={value.everyone || value.readers.includes(person.username)} disabled={value.everyone}
          onChange={on => onChange({ ...value, readers: toggle(value.readers, person.username, on) })} />)}
      </div>
    </fieldset>
    <fieldset className="min-w-0 space-y-1">
      <legend className="font-semibold">Who can add files</legend>
      <div className="max-h-48 overflow-y-auto">
        {people.filter(person => person.can_add || person.username === creator).map(person =>
          <PersonBox key={person.username} person={person} locked={person.username === creator} note="creator"
            checked={value.adders.includes(person.username)}
            onChange={on => onChange({
              ...value, adders: toggle(value.adders, person.username, on),
              readers: on ? toggle(value.readers, person.username, true) : value.readers,
            })} />)}
      </div>
    </fieldset>
  </>
}

/** Change who can read or add to a top-level folder created in the app (its creator or an admin). */
export function EditFolderAccess({ folder, open, onOpenChange, onSaved }: {
  folder: string, open: boolean, onOpenChange: (open: boolean) => void, onSaved?: () => Promise<unknown> | void,
}) {
  const cache = useQueryClient()
  const people = usePeople(open)
  const current = useQuery({
    queryKey: ['folder-access', folder], queryFn: () => api(cache, '/api/upload/folder-access', 'GET', { folder }),
    enabled: open, retry: false,
  })
  const [value, setValue] = useState<FolderPeople | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  function changeOpen(next: boolean) {
    if (!next) { setValue(null); setError('') }
    onOpenChange(next)
  }
  const known = new Set(people.data?.map(person => person.username))
  const shown = value ?? (current.data && people.data ? {
    // Removed accounts drop out of the lists the next time the folder is saved.
    readers: current.data.readers.filter(name => known.has(name)), everyone: current.data.everyone,
    adders: current.data.adders.filter(name => known.has(name)),
  } : null)
  async function save() {
    if (!shown || busy) return
    setBusy(true)
    setError('')
    try {
      await api(cache, '/api/folders/{folder}', 'PATCH', { folder }, shown)
      await Promise.all([
        cache.invalidateQueries({ queryKey: ['folder-access', folder] }),
        cache.invalidateQueries({ queryKey: ['upload', 'folders'] }),
        cache.invalidateQueries({ queryKey: ['folder-audience'] }),
        onSaved?.(),
      ])
      changeOpen(false)
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : 'Request failed')
    } finally {
      setBusy(false)
    }
  }
  const failed = people.error ?? current.error
  return <Dialog.Root open={open} onOpenChange={changeOpen}>
    <Dialog.Portal>
      <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
      <Dialog.Popup className={dialogPopup}>
        <Dialog.Title className="font-semibold">Edit access to <span className="font-mono">{folder}</span></Dialog.Title>
        {failed ? <p role="alert">{failed instanceof ApiError ? failed.detail : 'Request failed'}</p>
          : !shown || !current.data || !people.data ? <p role="status">Loading…</p>
          : <FolderPeoplePicker people={people.data} creator={current.data.created_by} value={shown} onChange={setValue} />}
        {error && <p role="alert" className="text-destructive">{error}</p>}
        <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button disabled={!shown || busy} onClick={() => void save()}>Save access</Button></div>
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>
}

/** Delete an empty folder created in the app. While it still holds something the button says why it is off. */
export function DeleteFolder({ folder, empty, onDeleted }: { folder: string, empty: boolean, onDeleted: () => Promise<unknown> | void }) {
  const cache = useQueryClient()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const hint = 'delete-folder-hint-' + folder.replace(/\W+/g, '-')
  async function remove() {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await api(cache, '/api/folders/{folder}', 'DELETE', { folder })
      setOpen(false)
      await onDeleted()
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : 'Request failed')
    } finally {
      setBusy(false)
    }
  }
  return <div className="space-y-1">
    <Button variant="outline" className="text-destructive" disabled={!empty} aria-describedby={empty ? undefined : hint} onClick={() => { setError(''); setOpen(true) }}>Delete folder</Button>
    {!empty && <p id={hint} className="text-xs text-subtle-foreground">Empty the folder first to delete it.</p>}
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Popup className={dialogPopup}>
          <Dialog.Title className="font-semibold">Delete <span className="font-mono">{folder}</span>?</Dialog.Title>
          <p>Only an empty folder can be deleted, so no files are lost.</p>
          {error && <p role="alert" className="text-destructive">{error}</p>}
          <div className="flex flex-wrap gap-2"><Dialog.Close render={<Button variant="outline" />}>Cancel</Dialog.Close><Button disabled={busy} onClick={() => void remove()}>Confirm delete</Button></div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  </div>
}
