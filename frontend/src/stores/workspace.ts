import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface WorkspaceState {
  sidebarCollapsed: boolean
  activityExpanded: boolean
  activityTab: string
  activityHeight: number

  selectedJob: string
  selectedTask: string
  attempt: number

  toggleSidebar: () => void
  toggleActivity: () => void
  setActivityTab: (tab: string) => void
  setActivityHeight: (height: number) => void

  setSelectedJob: (job: string) => void
  setSelectedTask: (task: string) => void
  setAttempt: (attempt: number) => void
  openLogs: (dag: string, run: string, task?: string) => void
}

export const useWorkspaceStore = create<WorkspaceState>()(
  persist(
    set => ({
      sidebarCollapsed: false,
      activityExpanded: false,
      activityTab: 'Activity Timeline',
      activityHeight: 280,

      selectedJob: '',
      selectedTask: '',
      attempt: 1,

      toggleSidebar: () =>
        set(state => ({
          sidebarCollapsed: !state.sidebarCollapsed,
        })),

      toggleActivity: () =>
        set(state => ({
          activityExpanded: !state.activityExpanded,
        })),

      setActivityTab: tab =>
        set({ activityTab: tab }),

      setActivityHeight: height =>
        set({ activityHeight: Math.max(160, Math.min(1200, height)) }),

      setSelectedJob: job =>
        set({
          selectedJob: job,
          selectedTask: '',
          attempt: 1,
        }),

      setSelectedTask: task =>
        set({
          selectedTask: task,
          attempt: 1,
        }),

      setAttempt: attempt => set({ attempt }),

      openLogs: (dag, run, task = '') =>
        set({
          activityExpanded: true,
          activityTab: 'Technical Logs',
          selectedJob: JSON.stringify([dag, run]),
          selectedTask: task,
          attempt: 0,
        }),
    }),
    {
      name: 'medharmoniq-workspace-v9',
      version: 1,
      partialize: state => ({
        sidebarCollapsed: state.sidebarCollapsed,
        activityExpanded: state.activityExpanded,
        activityTab: state.activityTab,
        activityHeight: state.activityHeight,
      }),
    },
  ),
)
