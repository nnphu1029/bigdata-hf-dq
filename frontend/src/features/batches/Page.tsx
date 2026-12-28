export default function Page() {
  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-3xl font-semibold tracking-tight">
          Data Batches
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Manage datasets, batch lifecycle and processing history.
        </p>
      </div>

      <div className="flex min-h-64 items-center justify-center rounded-lg border border-dashed bg-card">
        <div className="text-center">
          <p className="font-medium">Workspace under development</p>
          <p className="mt-1 text-xs text-muted-foreground">
            Business components will be integrated in subsequent stages.
          </p>
        </div>
      </div>
    </section>
  )
}
