import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'

import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/authStore'

function SessionCache({ children }: { children: ReactNode }) {
  const [client] = useState(() => new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: (count, error) => count < 1 && (!(error instanceof ApiError) || error.retryable),
      },
      mutations: { retry: false },
    },
  }))
  useEffect(() => () => client.clear(), [client])
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

export default function SessionQueryProvider({ children }: { children: ReactNode }) {
  const revision = useAuthStore((state) => state.revision)
  // 迟到的 mutation 只能写回原来的缓存实例。
  return <SessionCache key={revision}>{children}</SessionCache>
}
