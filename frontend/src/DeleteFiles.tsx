import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Dialog } from '@base-ui/react/dialog'
import { Trash2 } from 'lucide-react'
import { api, ApiError } from './api/client'
import { dialogPopup } from './folderPeople'
import type { components } from './api/schema'
import { Button } from './components/ui/button'

type Entry = components['schemas']['FileEntry']

/** Select all, the number selected, and Delete for the files in the open folder. */
export function SelectionBar({ files, selected, setSelected, onDone }: {
  files: Entry[], selected: Entry[], setSelected: (ids: number[]) => void, onDone: () => void,
}) {
  const cache = useQueryClient()
  const all = useRef<HTMLInputElement>(null)
  const stop = useRef(false)
  // The files named in the dialog are fixed when it opens, so a refresh behind it can't change them.
  const [batch, setBatch] = useState<Entry[] | null>(null)
  const [done, setDone] = useState(0)
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<{ deleted: number, failed: { name: string, reason: string }[], left: number } | null>(null)
  const some = selected.length > 0 && selected.length < files.length
  useEffect(() => { if (all.current) all.current.indeterminate = some }, [some])
  // Leaving the page stops after the file being deleted.
  useEffect(() => { stop.current = false; return () => { stop.current = true } }, [])
  const count = (n: number) => n + (n === 1 ? ' file' : ' files')

  async function run() {
    if (!batch || running) return
    setRunning(true); setDone(0); stop.current = false
    const failed: { name: string, reason: string }[] = []
    let tried = 0
    // One request per file: each gets its own permission check and audit row.
    for (const file of batch) {
      if (stop.current) break
      try {
        await api(cache, '/api/files/{file_id}', 'DELETE', { file_id: file.file_id })
      } catch (e) {
        failed.push({ name: file.name, reason: e instanceof ApiError ? e.detail : 'Request failed' })
      }
      tried += 1
      setDone(tried)
    }
    await Promise.all([
      cache.invalidateQueries({ queryKey: ['files'] }),
      cache.invalidateQueries({ queryKey: ['upload', 'folders'] }),
    ])
    setRunning(false)
    if (!failed.length && tried === batch.length) { setBatch(null); setSelected([]); onDone() }
    else setResult({ deleted: tried - failed.length, failed, left: batch.length - tried })
  }
  function close() {
    if (result) onDone()
    setBatch(null); setResult(null)
  }

  // The dialog stays when the last file goes, so its result is always seen.
  return <div className={files.length ? 'mb-2 flex min-h-11 flex-wrap items-center gap-2 text-sm' : undefined}>
    {files.length > 0 && <label className="flex min-h-11 cursor-pointer items-center gap-2 pr-2">
      <input ref={all} type="checkbox" className="size-4 shrink-0" checked={files.length > 0 && selected.length === files.length}
        onChange={event => setSelected(event.target.checked ? files.map(file => file.file_id) : [])} />
      Select all ({files.length})
    </label>}
    <span role="status" className="text-subtle-foreground">{selected.length ? selected.length + ' selected' : ''}</span>
    {selected.length > 0 && <div className="ml-auto flex items-center gap-2">
      <Button variant="ghost" className="min-h-11" title="Untick all files. Nothing is deleted." onClick={() => { setSelected([]); all.current?.focus() }}>Clear selection</Button>
      <Button variant="outline" className="min-h-11 text-destructive" aria-label="Delete selected" onClick={() => { setResult(null); setDone(0); setBatch(selected) }}><Trash2 aria-hidden="true" /> Delete</Button>
    </div>}
    <Dialog.Root open={!!batch} onOpenChange={open => { if (!open && !running) close() }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Popup className={dialogPopup}>
          {result ? <>
            <Dialog.Title className="font-semibold">{count(result.deleted)} deleted</Dialog.Title>
            {result.failed.length > 0 && <div role="alert" className="space-y-2">
              <p>{count(result.failed.length)} could not be deleted:</p>
              <ul className="max-h-48 overflow-y-auto rounded-lg border p-2">{result.failed.map((item, i) => <li key={i} className="[overflow-wrap:anywhere]">{item.name}: {item.reason}</li>)}</ul>
            </div>}
            {result.left > 0 && <p>Stopped. {count(result.left)} not touched.</p>}
            <Button className="min-h-11" onClick={close}>Close</Button>
          </> : batch && <>
            <Dialog.Title className="font-semibold">Delete {count(batch.length)}?</Dialog.Title>
            <p>This can't be undone. Answers will no longer use {batch.length === 1 ? 'this file' : 'these files'}.</p>
            <ul aria-label="Files to delete" tabIndex={0} className="max-h-48 overflow-y-auto rounded-lg border p-2">{batch.map(file => <li key={file.file_id} className="[overflow-wrap:anywhere]">{file.name}</li>)}</ul>
            {running && <p role="status">{done} of {batch.length} done</p>}
            <div className="flex flex-wrap gap-2">
              {running ? <Button variant="outline" className="min-h-11" onClick={() => { stop.current = true }}>Stop</Button> : <>
                <Dialog.Close render={<Button variant="outline" className="min-h-11" />}>Cancel</Dialog.Close>
                <Button variant="destructive" className="min-h-11" onClick={() => void run()}>Delete {count(batch.length)}</Button>
              </>}
            </div>
          </>}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  </div>
}
