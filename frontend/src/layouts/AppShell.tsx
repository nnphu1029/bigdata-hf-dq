import { useWorkspaceStore } from '../stores/workspace'
import { Outlet, useLocation } from 'react-router-dom'
import { Sidebar } from './Sidebar'
import { Header } from './Header'
import { ActivityPanel } from './ActivityPanel'
import { navigation } from '../shared/constants/navigation'

export function AppShell() {
  const collapsed = useWorkspaceStore(s => s.sidebarCollapsed)
  const toggleSidebar = useWorkspaceStore(s => s.toggleSidebar)
  const { pathname } = useLocation()

  const title = navigation
    .flatMap(group => group.items)
    .find(item => item.path === pathname)?.label ?? 'Workspace'

  return (
    <div className="flex h-full min-h-0 w-full overflow-hidden bg-background text-foreground">
      <Sidebar
        collapsed={collapsed}
        onToggle={toggleSidebar}
      />

      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <Header title={title} />

        <main className="min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain p-6">
          <Outlet />
        </main>

        <ActivityPanel />
      </div>
    </div>
  )
}
