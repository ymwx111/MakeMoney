import { bindings, defineConfig } from 'cf/config'

export default defineConfig({
  worker: {
    name: 'makemoney-cloudflare',
    entrypoint: './src/index.ts',
    compatibilityDate: '2026-12-04',
    compatibilityFlags: ['nodejs_compat'],
    env: { ASSETS: bindings.assets() },
    // The build input directory is configured as ../frontend/dist in wrangler.jsonc.
    assets: {
      notFoundHandling: 'single-page-application',
      runWorkerFirst: ['/api/*', '/health'],
    },
    observability: {
      enabled: true,
      redactQueryString: true,
      logs: { enabled: true, headSamplingRate: 1, invocationLogs: false },
      traces: { enabled: true, headSamplingRate: 0.1 },
    },
  },
})
