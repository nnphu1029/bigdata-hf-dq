import { useQuery } from '@tanstack/react-query'
import { getHealth } from '../services/system'
import { queryKeys } from '../query-keys'

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.system.health,
    queryFn: ({ signal }) => getHealth(signal),
    staleTime: 30_000,
    refetchInterval: query =>
      query.state.status === 'error' ? 60_000 : 30_000,
  })
}
