/* oxlint-disable react/only-export-components */
import { lazy, Suspense } from 'react'
import { createBrowserRouter, Link } from 'react-router-dom'
import { AppShell } from '../layouts/AppShell'

const Overview = lazy(() => import('../features/overview/Page'))
const Batches = lazy(() => import('../features/batches/Page'))
const Ingestion = lazy(() => import('../features/ingestion/Page'))
const Harmonization = lazy(() => import('../features/harmonization/Page'))
const DataQuality = lazy(() => import('../features/data-quality/Page'))
const Correction = lazy(() => import('../features/correction/Page'))
const Gold = lazy(() => import('../features/gold/Page'))
const SystemMonitor = lazy(() => import('../features/observability/Page'))
const Benchmark = lazy(() => import('../features/benchmark/Page'))

function LoadingPage() {
  return (
    <div role="status" className="space-y-4 animate-pulse">
      <div className="h-8 w-48 rounded bg-muted" />
      <div className="h-4 w-72 rounded bg-muted" />
      <div className="h-64 rounded-lg border bg-card" />
      <span className="sr-only">Loading workspace</span>
    </div>
  )
}

function NotFound() {
  return (
    <div className="flex min-h-64 flex-col items-center justify-center gap-3">
      <h1 className="text-3xl font-semibold">404</h1>
      <p className="text-muted-foreground">Workspace not found</p>
      <Link to="/" className="text-primary underline">
        Return to Overview
      </Link>
    </div>
  )
}

export const router = createBrowserRouter([
  {
    path: '/',
    element: <AppShell />,
    children: [
      { index: true, element: <Overview /> },
      { path: 'batches', element: <Batches /> },
      { path: 'ingestion', element: <Ingestion /> },
      { path: 'harmonization', element: <Harmonization /> },
      { path: 'quality', element: <DataQuality /> },
      { path: 'correction', element: <Correction /> },
      { path: 'gold', element: <Gold /> },
      { path: 'system', element: <SystemMonitor /> },
      { path: 'benchmark', element: <Benchmark /> },
      { path: '*', element: <NotFound /> },
    ].map(route => ({
      ...route,
      element: (
        <Suspense fallback={<LoadingPage />}>
          {route.element}
        </Suspense>
      ),
    })),
  },
])
