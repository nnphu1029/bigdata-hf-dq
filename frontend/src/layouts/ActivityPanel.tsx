import { useRef, type PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspaceStore } from '../stores/workspace'
import { Activity, ChevronUp, ChevronDown } from 'lucide-react'
import {
  TimelineView,
  LogsView,
  JobsView,
  ResourcesView,
} from '../features/observability/components/ActivityViews'

import { ServiceHealthView } from '../features/observability/components/ServiceHealthView'

const tabs = [
  'Activity Timeline',
  'Technical Logs',
  'Jobs',
  'Resources',
  'Service Health',
]

export function ActivityPanel() {
  const { t } = useTranslation()
  const expanded = useWorkspaceStore(s => s.activityExpanded)
  const activeTab = useWorkspaceStore(s => s.activityTab)
  const height = useWorkspaceStore(s => s.activityHeight)
  const toggleActivity = useWorkspaceStore(s => s.toggleActivity)
  const setActiveTab = useWorkspaceStore(s => s.setActivityTab)
  const setHeight = useWorkspaceStore(s => s.setActivityHeight)

  const panelRef = useRef<HTMLElement>(null)
  const drag = useRef<{
    y: number
    height: number
    current: number
  } | null>(null)

  function clampHeight(value: number) {
    const parentHeight =
      panelRef.current?.parentElement?.clientHeight ?? window.innerHeight

    const maximum = Math.max(
      160,
      Math.min(1200, Math.floor(parentHeight * 0.75)),
    )

    return Math.max(160, Math.min(maximum, value))
  }

  function startResize(event: PointerEvent<HTMLDivElement>) {
    if (!expanded || event.button !== 0) return

    const current = panelRef.current?.offsetHeight ?? height

    drag.current = {
      y: event.clientY,
      height: current,
      current,
    }

    event.currentTarget.setPointerCapture(event.pointerId)
    event.preventDefault()
  }

  function resize(event: PointerEvent<HTMLDivElement>) {
    const state = drag.current
    if (!state || !panelRef.current) return

    state.current = clampHeight(
      state.height + state.y - event.clientY,
    )

    panelRef.current.style.height = `${state.current}px`
  }

  function finishResize() {
    if (!drag.current) return

    const next = drag.current.current
    drag.current = null
    setHeight(next)
  }

  return (
    <section
      ref={panelRef}
      className="activity-panel flex shrink-0 flex-col overflow-hidden border-t"
      style={{
        height: expanded
          ? `${height}px`
          : 'var(--activity-collapsed-height)',
        maxHeight: expanded ? '75%' : undefined,
      }}
      aria-label={t('System activity')}
    >
      {expanded && (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label={t('Resize activity panel')}
          tabIndex={0}
          className="activity-resize-handle"
          onPointerDown={startResize}
          onPointerMove={resize}
          onPointerUp={finishResize}
          onPointerCancel={finishResize}
          onLostPointerCapture={finishResize}
          onDoubleClick={toggleActivity}
          onKeyDown={event => {
            if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
              event.preventDefault()
              const current = panelRef.current?.offsetHeight ?? height
              setHeight(clampHeight(
                current + (event.key === 'ArrowUp' ? 24 : -24),
              ))
            }
          }}
        >
          <span />
        </div>
      )}

      <button
        type="button"
        aria-expanded={expanded}
        onClick={toggleActivity}
        className="activity-header flex h-9 shrink-0 items-center justify-between px-4 text-xs"
      >
        <span className="flex items-center gap-2 font-medium">
          <Activity size={15} className="activity-accent" />
          {t('System Activity')}
        </span>

        <span className="flex items-center gap-3 text-muted-foreground">
          {t(expanded ? 'Collapse' : 'Expand')}
          {expanded
            ? <ChevronDown size={16} />
            : <ChevronUp size={16} />}
        </span>
      </button>

      {expanded && (
        <>
          <div
            className="activity-tabs flex shrink-0 gap-2 overflow-x-auto border-y px-4"
            role="group"
            aria-label={t('Activity views')}
          >
            {tabs.map(tab => (
              <button
                key={tab}
                type="button"
                aria-pressed={activeTab === tab}
                onClick={() => setActiveTab(tab)}
                className="activity-tab whitespace-nowrap px-3 py-2 text-xs"
              >
                {t(tab)}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 overflow-auto overscroll-contain p-3 text-xs">
            {activeTab === 'Activity Timeline' && <TimelineView />}
            {activeTab === 'Technical Logs' && <LogsView />}
            {activeTab === 'Jobs' && <JobsView />}
            {activeTab === 'Resources' && <ResourcesView />}
            {activeTab === 'Service Health' && <ServiceHealthView />}
          </div>
        </>
      )}
    </section>
  )
}
