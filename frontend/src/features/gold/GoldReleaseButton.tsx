import { useRef, useState } from 'react'
import { Award, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { GoldWorkspace } from './Page'

export function GoldReleaseButton({
  source,
  batchId,
}: {
  source: string
  batchId: string
}) {
  const { t } = useTranslation()
  const dialog = useRef<HTMLDialogElement>(null)
  const [loaded, setLoaded] = useState(false)

  return (
    <>
      <button
        type="button"
        className="inline-flex items-center gap-2 rounded-md border px-4 py-2 text-sm font-medium hover:bg-muted"
        onClick={() => {
          setLoaded(true)
          dialog.current?.showModal()
        }}
      >
        <Award size={16} />
        {t('Gold Registry')}
      </button>

      <dialog
        ref={dialog}
        aria-labelledby="gold-dialog-title"
        className="fixed inset-0 m-auto max-h-[85dvh] w-[min(96vw,680px)] overflow-auto rounded-xl border bg-background p-5 text-foreground shadow-xl backdrop:bg-black/50"
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 id="gold-dialog-title" className="text-lg font-semibold">
            {t('Gold Registry')}
          </h2>

          <button
            type="button"
            aria-label={t('Close')}
            className="rounded-md p-2 hover:bg-muted"
            onClick={() => dialog.current?.close()}
          >
            <X size={18} />
          </button>
        </div>

        {loaded && (
          <GoldWorkspace
            key={`${source}:${batchId}`}
            source={source}
            batchId={batchId}
          />
        )}
      </dialog>
    </>
  )
}
