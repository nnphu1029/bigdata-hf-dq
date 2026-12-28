import { useTranslation } from 'react-i18next'
import { useWorkspaceStore } from '../stores/workspace'
import { Activity, ChevronUp, ChevronDown } from 'lucide-react'

const tabs = ['Activity Timeline', 'Technical Logs', 'Jobs', 'Resources']

export function ActivityPanel() {
  const { t } = useTranslation()
  const expanded = useWorkspaceStore(s => s.activityExpanded)
  const activeTab = useWorkspaceStore(s => s.activityTab)
  const toggleActivity = useWorkspaceStore(s => s.toggleActivity)
  const setActiveTab = useWorkspaceStore(s => s.setActivityTab)

  return (
    <section
      className="flex shrink-0 flex-col border-t bg-card"
      style={{ height: expanded ? 220 : 36 }}
      aria-label={t('System activity')}
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={toggleActivity}
        className="flex h-9 shrink-0 items-center justify-between px-4 text-xs"
      >
        <span className="flex items-center gap-2 font-medium">
          <Activity size={15} className="text-primary" />
          {t('System Activity')}
        </span>
        <span className="flex items-center gap-3 text-muted-foreground">
          {t('Activity feed not connected')}
          {expanded ? <ChevronDown size={16} /> : <ChevronUp size={16} />}
        </span>
      </button>

      {expanded && (
        <>
          <div className="flex gap-4 border-y px-4" role="group" aria-label={t('Activity views')}>
            {tabs.map(tab => (
              <button
                key={t(tab)}
                type="button"
                aria-pressed={activeTab === tab}
                onClick={() => setActiveTab(tab)}
                className={`border-b-2 py-2 text-xs ${
                  activeTab === tab
                    ? 'border-primary font-medium text-primary'
                    : 'border-transparent text-muted-foreground'
                }`}
              >
                {t(tab)}
              </button>
            ))}
          </div>
          <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
            {t(activeTab)} — {t('awaiting backend integration')}
          </div>
        </>
      )}
    </section>
  )
}
