import { useState } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { Sidebar } from './Sidebar'
import { Header } from './Header'
import { ActivityPanel } from './ActivityPanel'
import { navigation } from '../shared/constants/navigation'

export function AppShell() {
  const [collapsed, setCollapsed] = useState(false)
  const { pathname } = useLocation()

  const title = navigation
    .flatMap(group => group.items)
    .find(item => item.path === pathname)?.label ?? 'Workspace'

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-background text-foreground">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed(value => !value)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header title={title} />

        <main className="min-h-0 flex-1 overflow-auto p-6">
          <Outlet />
        </main>

        <ActivityPanel />
      </div>
    </div>
  )
}
