export const queryKeys = {
  system: {
    all: ['system'] as const,
    health: ['system', 'health'] as const,
  },
  batches: {
    all: ['batches'] as const,
    list: (query = '') => ['batches', 'list', query] as const,
    detail: (source: string, batchId: string) =>
      ['batches', 'detail', source, batchId] as const,
  },
}
