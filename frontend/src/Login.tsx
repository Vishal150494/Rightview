import { useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, sessionKey } from './api/client'
import { Alert, AlertDescription } from './components/ui/alert'
import { Button } from './components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from './components/ui/card'
import { Input } from './components/ui/input'
import { Label } from './components/ui/label'

export default function Login() {
  const cache = useQueryClient()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [showPassword, setShowPassword] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    setShowPassword(false)
    const form = new FormData(event.currentTarget)
    setPending(true)
    setError('')
    try {
      const identity = await api(cache, '/api/login', 'POST', {
        username: String(form.get('username')).trim(),
        password: String(form.get('password')),
      })
      cache.setQueryData(sessionKey, identity)
    } catch (failure) {
      const status = failure instanceof ApiError ? failure.status : undefined
      setError(status === 401 ? 'Wrong username or password'
        : status === 429 ? 'Too many attempts. Try again in a minute.'
        : "Can't reach Rightview right now")
    } finally {
      setPending(false)
    }
  }

  return (
    <main className="grid min-h-svh place-items-center bg-background p-5">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle><h1 className="text-2xl font-semibold tracking-tight">Rightview</h1></CardTitle>
          <p className="text-sm text-muted-foreground">Log in to ask about your documents.</p>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="grid gap-5">
            <div className="grid gap-2">
              <Label htmlFor="username">Username</Label>
              <Input
                id="username"
                name="username"
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                inputMode="text"
                required
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="password">Password</Label>
              <div className="relative">
              <Input
                id="password"
                name="password"
                type={showPassword ? 'text' : 'password'}
                className="pr-16"
                autoComplete="current-password"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                required
              />
              <button type="button" aria-label={showPassword ? 'Hide password' : 'Show password'} aria-pressed={showPassword}
                className="absolute right-0 top-1/2 min-h-11 min-w-11 -translate-y-1/2 px-2 text-sm"
                onClick={() => setShowPassword(value => !value)}><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="mx-auto h-5 w-5"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>{showPassword && <path d="M3 3l18 18"/>}</svg></button>
              </div>
            </div>
            {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
            <Button type="submit" disabled={pending} className="h-11">Log in</Button>
          </form>
        </CardContent>
      </Card>
    </main>
  )
}
