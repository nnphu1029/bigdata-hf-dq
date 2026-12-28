import { create } from 'zustand'

interface WorkspaceState {
  sidebarCollapsed: boolean
  activityExpanded: boolean
  activityTab: string

  toggleSidebar: () => void
  toggleActivity: () => void
  setActivityTab: (tab: string) => void
}

export const useWorkspaceStore = create<WorkspaceState>(set => ({
  sidebarCollapsed: false,
  activityExpanded: false,
  activityTab: 'Activity Timeline',

  toggleSidebar: () =>
    set(state => ({
      sidebarCollapsed: !state.sidebarCollapsed,
    })),

  toggleActivity: () =>
    set(state => ({
      activityExpanded: !state.activityExpanded,
    })),

  setActivityTab: tab => set({ activityTab: tab }),
}))
