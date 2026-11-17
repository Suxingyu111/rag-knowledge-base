import { create } from 'zustand'
import type { MeResponse } from '@/client/types.gen'

export const TOKEN_KEY = 'kb.access-token'
const initialToken = localStorage.getItem(TOKEN_KEY)

interface AuthState {
  status: 'anonymous' | 'authenticating' | 'authenticated'
  token: string | null
  revision: number
  account: MeResponse | null
  sessionNotice?: string
  setSession: (token: string, account: MeResponse) => void
  restoreToken: (token: string | null) => void
  clearSession: (notice?: string) => void
}

export const useAuthStore = create<AuthState>((set) => ({
  status: initialToken ? 'authenticating' : 'anonymous',
  token: initialToken,
  account: null,
  revision: 0,
  setSession(token, account) {
    localStorage.setItem(TOKEN_KEY, token)
    set((state) => {
      const sameScope = state.token === token && state.account?.user.id === account.user.id
        && state.account.is_admin === account.is_admin
        && JSON.stringify(state.account.permission_tags ?? []) === JSON.stringify(account.permission_tags ?? [])
      return { status: 'authenticated', token, account, sessionNotice: undefined, revision: state.revision + Number(!sameScope) }
    })
  },
  restoreToken(token) {
    set((state) => ({ status: token ? 'authenticating' : 'anonymous', token, account: null, revision: state.revision + 1 }))
  },
  clearSession(sessionNotice) {
    localStorage.removeItem(TOKEN_KEY)
    set((state) => ({ status: 'anonymous', token: null, account: null, sessionNotice, revision: state.revision + 1 }))
  },
}))

export const selectIsAdmin = (state: AuthState) => state.account?.is_admin === true

/** 只让发出该请求的登录态处理 401，避免迟到的响应登出新账号。 */
export function expireSession(authorization: string | null, notice?: string) {
  const { token, clearSession } = useAuthStore.getState()
  if (token && authorization === `Bearer ${token}`) clearSession(notice)
}
