import { RotateCw } from 'lucide-react'
import { Button } from './components/ui/button'
import { Alert, AlertDescription } from './components/ui/alert'

export function UploadLoading() {
  const block = 'rounded-lg bg-muted motion-safe:animate-pulse'
  return <div role="status" aria-label="Loading folders" className="grid min-w-0 gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
    <span className="sr-only">Loading folders</span>
    <div data-skeleton className={block + ' h-56'} />
    <div className="min-w-0 space-y-4">
      <div className="flex gap-3"><div data-skeleton className={block + ' h-36 w-32'} /><div data-skeleton className={block + ' h-36 w-32'} /></div>
      {[0, 1, 2].map(row => <div key={row} data-skeleton className={block + ' h-14 w-full'} />)}
    </div>
  </div>
}

export function UploadLoadError({ retry }: { retry: () => void }) {
  return <Alert variant="destructive" className="space-y-2">
    <AlertDescription>Couldn't load your files. Check that Rightview is running, then try again.</AlertDescription>
    <Button variant="outline" onClick={retry}><RotateCw aria-hidden="true" /> Try again</Button>
  </Alert>
}
