import { api } from '@/api/client'
import type { LoginRequest, LoginResponse, MeResponse } from '@/client/types.gen'
import { useAuthStore } from '@/stores/authStore'

export function login(values: LoginRequest) {
  return api.post<LoginResponse>('/auth/login', values, { silent: true })
}

export async function refreshAccount(signal?: AbortSignal) {
  const token = useAuthStore.getState().token
  if (!token) return
  const account = await api.get<MeResponse>('/auth/me', { signal, silent: true })
  if (!signal?.aborted && useAuthStore.getState().token === token) {
    useAuthStore.getState().setSession(token, account)
  }
}
