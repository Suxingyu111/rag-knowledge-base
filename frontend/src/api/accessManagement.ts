import { useQuery } from '@tanstack/react-query'

import { api } from '@/api/client'
import type { RoleRead } from '@/client/types.gen'

export const roleListKey = ['access', 'roles'] as const
export const userListKey = ['access', 'users'] as const

export const roleListQuery = {
  queryKey: roleListKey,
  queryFn: ({ signal }: { signal: AbortSignal }) => api.get<RoleRead[]>('/roles', { signal, silent: true }),
}

export function useRolePermissionTags(enabled: boolean) {
  const query = useQuery({ ...roleListQuery, enabled, staleTime: 0 })
  const tags = [...new Set(query.data?.flatMap((role) => role.permission_tags ?? []) ?? [])].sort()
  return { tags, isSuccess: query.isSuccess, isError: query.isError, error: query.error, isFetching: query.isFetching, refetch: query.refetch }
}

export const rolePath = (id: string) => `/roles/${encodeURIComponent(id)}`
export const userPath = (id: string) => `/users/${encodeURIComponent(id)}`
