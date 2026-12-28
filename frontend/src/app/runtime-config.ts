import { z } from 'zod'

const configSchema = z.object({
  environment: z.enum(['local', 'distributed']),
  apiBaseUrl: z.literal('/api/v1'),
  defaultTheme: z.enum(['light', 'dark', 'system']),
})

export type RuntimeConfig = z.infer<typeof configSchema>

let config: RuntimeConfig | undefined

export async function loadRuntimeConfig(): Promise<RuntimeConfig> {
  const response = await fetch('/config.json', {
    cache: 'no-store',
  })

  if (!response.ok) {
    throw new Error('Unable to load runtime configuration')
  }

  config = configSchema.parse(await response.json())
  return config
}

export function getRuntimeConfig(): RuntimeConfig {
  if (!config) {
    throw new Error('Runtime configuration not initialized')
  }

  return config
}
