import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, sessionKey, type Identity } from './api/client'
import type { components } from './api/schema'

type MapFolder = components['schemas']['MapFolder']

// Isometric grid: cell (i, j) sits at x = 240 + (i - j) * 56, y = 94 + (i + j) * 28 in a 480 x 310 box.
const cell = (i: number, j: number) => ({ x: 240 + (i - j) * 56, y: 94 + (i + j) * 28, depth: i + j })
// Up to 8 lit blocks, back to front; the 4 dark blocks are fixed decoration and say nothing about real folders.
const LIT = [[1, 1], [2, 1], [1, 2], [2, 2], [3, 1], [1, 3], [3, 2], [2, 3]].map(([i, j]) => cell(i, j))
const DARK = [[0, 0], [1, 0], [2, 0], [0, 2]].map(([i, j]) => cell(i, j))
const MAX = 8
const W = 34
const H = 17

function shorten(name: string) {
  return name.length > 11 ? `${name.slice(0, 10)}…` : name
}

function faces(x: number, y: number, h: number) {
  const top = y - h
  return {
    top: `${x},${top - H} ${x + W},${top} ${x},${top + H} ${x - W},${top}`,
    left: `${x - W},${top} ${x},${top + H} ${x},${y + H} ${x - W},${y}`,
    right: `${x + W},${top} ${x},${top + H} ${x},${y + H} ${x + W},${y}`,
  }
}

type Block = { name: string, label: string, count: number | null, x: number, y: number, depth: number }

/** Blocks for the lit folders: at most 8, or 7 and a "+N more" block. */
function blocks(folders: MapFolder[]): Block[] {
  const shown = folders.length > MAX ? folders.slice(0, MAX - 1) : folders
  const list: Block[] = shown.map((folder, n) => ({ name: folder.folder, label: shorten(folder.folder), count: folder.files, ...LIT[n] }))
  if (folders.length > MAX) list.push({ name: `${folders.length - shown.length} more`, label: `+${folders.length - shown.length} more`, count: null, ...LIT[MAX - 1] })
  return list
}

/** The access map picture for a list of folders. Employees' lists come from the server and hold only readable folders. */
export function AccessMapPicture({ folders, admin = false, loading = false, className = '' }: { folders: MapFolder[], admin?: boolean, loading?: boolean, className?: string }) {
  const lit = blocks(folders)
  const names = folders.map(folder => folder.folder)
  const label = loading ? 'Loading the folders you can read' : `${admin ? 'Top-level folders' : 'Folders you can read'}: ${names.length ? names.join(', ') : 'none'}`
  const drawn: (Block & { dark: boolean })[] = [
    ...DARK.map(spot => ({ ...spot, name: '', label: '', count: null, dark: true })),
    ...lit.map(block => ({ ...block, dark: false })),
  ].sort((a, b) => a.depth - b.depth || a.x - b.x)
  return <figure className={`m-0 min-w-0 ${className}`}>
    <svg role="img" aria-label={label} viewBox="0 0 480 310" className="block h-auto w-full" data-testid="access-map">
      <polygon points="240,55 475,178 475,188 240,306 240,296" className="fill-border" />
      <polygon points="240,55 5,178 5,188 240,306 240,296" className="fill-border opacity-80" />
      <polygon points="240,55 475,178 240,296 5,178" className="fill-muted stroke-border" />
      {drawn.map(block => {
        const f = faces(block.x, block.y, block.dark ? 56 : 40)
        return block.dark
          ? <g key={`dark-${block.x}-${block.y}`} data-block="locked" className="stroke-input" strokeDasharray="4 3" strokeLinejoin="round">
            <polygon points={f.left} className="fill-input opacity-60" /><polygon points={f.right} className="fill-input opacity-40" /><polygon points={f.top} className="fill-border" />
          </g>
          : <g key={`lit-${block.name}`} data-block="lit" strokeLinejoin="round">
            <title>{block.count === null ? block.label : `${block.name}: ${block.count} ${block.count === 1 ? 'file' : 'files'}`}</title>
            <polygon points={f.left} className="fill-primary-hover dark:fill-secondary" /><polygon points={f.right} className="fill-primary-hover opacity-80 dark:fill-secondary" /><polygon points={f.top} className="fill-primary" />
            {block.count !== null && <text x={block.x} y={block.y - 40 + 6} textAnchor="middle" fontSize="17" fontWeight="600" className="fill-primary-foreground">{block.count}</text>}
          </g>
      })}
      {lit.map(block => <text key={`label-${block.name}`} x={block.x} y={block.y - 40 - H - 8} textAnchor="middle" fontSize="17" fontWeight="600"
        paintOrder="stroke" strokeWidth="4" strokeLinejoin="round" className="fill-foreground stroke-card" data-label>{block.label}</text>)}
    </svg>
    <figcaption className="sr-only">
      <ul>{folders.map(folder => <li key={folder.folder}>{folder.folder}: {folder.files} {folder.files === 1 ? 'file' : 'files'}{admin && folder.readers ? `, readable by ${folder.readers.join(', ') || 'nobody'}` : ''}</li>)}</ul>
    </figcaption>
  </figure>
}

/** The signed-in user's access map from GET /api/me/access-map (D87). */
export function AccessMap({ className = '' }: { className?: string }) {
  const cache = useQueryClient()
  const username = cache.getQueryData<Identity | null>(sessionKey)?.username
  const map = useQuery({ queryKey: ['access-map', username], queryFn: () => api(cache, '/api/me/access-map'), retry: false })
  return <AccessMapPicture folders={map.data?.lit ?? []} admin={map.data?.admin} loading={map.isPending} className={className} />
}
