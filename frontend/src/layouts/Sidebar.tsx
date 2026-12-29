import { useTranslation } from 'react-i18next'
import { useActiveBatch } from '../shared/hooks/use-active-batch'
import { NavLink } from 'react-router-dom'
import { PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { navigation } from '../shared/constants/navigation'

interface Props {
  collapsed: boolean
  onToggle: () => void
}

export function Sidebar({ collapsed, onToggle }: Props) {
  const { t } = useTranslation()
  const { batchPath } = useActiveBatch()
  return (
    <aside
      className="flex h-full min-h-0 shrink-0 flex-col overflow-hidden border-r transition-[width] duration-200"
      style={{
        width: collapsed
          ? 'var(--sidebar-collapsed-width)'
          : 'var(--sidebar-width)',
        background: 'var(--sidebar)',
        color: 'var(--sidebar-foreground)',
        borderColor: 'var(--sidebar-border)',
      }}
    >
      <div className="flex h-16 shrink-0 items-center gap-3 px-4">
        <img
          src="/favicon.svg"
          alt=""
          aria-hidden="true"
          className="size-9 shrink-0"
        />
        {!collapsed && (
          <div className="whitespace-nowrap">
            <div className="text-lg font-semibold">MedHarmoniQ</div>
            <div className="text-[10px] tracking-widest text-slate-400">
              {t('HEART FAILURE REGISTRY')}
            </div>
          </div>
        )}
      </div>

      <nav className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 py-4">
        {navigation.map(group => (
          <section key={t(group.label)} className="mb-6">
            {!collapsed && (
              <div className="mb-2 px-3 text-[10px] font-semibold tracking-widest text-slate-400">
                {t(group.label)}
              </div>
            )}
            {group.items.map(item => (
              <NavLink
                key={item.path}
                to={batchPath(item.path)}
                end={item.path === '/'}
                title={t(item.label)}
                className={({ isActive }) =>
                  `mb-1 flex h-10 items-center gap-3 rounded-md px-3
                  text-sm transition-colors
                  ${isActive
                    ? 'bg-teal-500/15 text-teal-300'
                    : 'text-slate-300 hover:bg-slate-800'}
                  ${collapsed ? 'justify-center' : ''}`
                }
              >
                <item.icon className="size-[18px] shrink-0" />
                {!collapsed && (
                  <span className="whitespace-nowrap">{t(item.label)}</span>
                )}
              </NavLink>
            ))}
          </section>
        ))}
      </nav>

      <button
        type="button"
        onClick={onToggle}
        aria-label={collapsed ? t('Expand sidebar') : t('Collapse sidebar')}
        className="flex h-12 shrink-0 items-center justify-center gap-3 border-t border-slate-700 text-slate-400 hover:text-white"
      >
        {collapsed
          ? <PanelLeftOpen size={18} />
          : <PanelLeftClose size={18} />}
        {!collapsed && <span>{t('Collapse sidebar')}</span>}
      </button>

      {!collapsed && (
        <div className="shrink-0 px-4 py-3 text-xs text-slate-500">
          {t('MedHarmoniQ')}
        </div>
      )}
    </aside>
  )
}
