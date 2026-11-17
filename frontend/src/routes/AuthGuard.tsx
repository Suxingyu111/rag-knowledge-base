import { Alert, Button, Spin } from 'antd'
import { useEffect, useState } from 'react'
import { Link, Navigate, Outlet, useLocation } from 'react-router-dom'

import { refreshAccount } from '@/api/auth'
import { ROUTE_PATHS } from '@/routes/paths'
import { selectIsAdmin, useAuthStore } from '@/stores/authStore'

export function SessionLoader() {
  const { status, token } = useAuthStore()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (status !== 'authenticating') return
    const controller = new AbortController()
    void refreshAccount(controller.signal).catch((cause: Error) => {
      if (!controller.signal.aborted) setError(cause.message)
    })
    return () => controller.abort()
  }, [status, token, attempt])

  useEffect(() => {
    if (status !== 'authenticated') return
    const controller = new AbortController()
    const refresh = () => { void refreshAccount(controller.signal).catch(() => {}) }
    window.addEventListener('focus', refresh)
    return () => {
      window.removeEventListener('focus', refresh)
      controller.abort()
    }
  }, [status, token])

  if (status === 'authenticating') {
    return <main className="kb-auth-loading">
      {error ? (
        <Alert showIcon type="error" title="无法验证登录状态" description={error}
          action={<Button onClick={() => { setError(''); setAttempt((value) => value + 1) }}>重试</Button>} />
      ) : <Spin size="large" aria-label="正在验证登录状态" />}
      <Button type="link" onClick={() => useAuthStore.getState().clearSession()}>返回登录</Button>
    </main>
  }

  return <Outlet />
}

export function RequireUser() {
  const accountId = useAuthStore((state) => state.account?.user.id)
  const location = useLocation()
  if (!accountId) {
    const next = location.pathname + location.search + location.hash
    return <Navigate replace to={`${ROUTE_PATHS.login}?next=${encodeURIComponent(next)}`} />
  }
  return <Outlet key={accountId} />
}

export function RequireAdmin() {
  const admin = useAuthStore(selectIsAdmin)
  return admin ? <Outlet /> : (
    <main className="kb-auth-loading">
      <Alert type="warning" showIcon title="无权访问此页面" description="此页面仅对管理员开放。" />
      <Link to={ROUTE_PATHS.chat}>返回知识问答</Link>
    </main>
  )
}
