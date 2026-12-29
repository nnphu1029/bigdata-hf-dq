import { beforeEach, describe, expect, it } from 'vitest'
import { useWorkspaceStore } from '../../src/stores/workspace'

beforeEach(() => {
  useWorkspaceStore.setState({
    sidebarCollapsed: false,
    activityExpanded: false,
    activityTab: 'Activity Timeline',
  })
})

describe('Workspace state', () => {
  it('toggles sidebar', () => {
    useWorkspaceStore.getState().toggleSidebar()
    expect(useWorkspaceStore.getState().sidebarCollapsed).toBe(true)
  })

  it('toggles activity panel', () => {
    useWorkspaceStore.getState().toggleActivity()
    expect(useWorkspaceStore.getState().activityExpanded).toBe(true)
  })

  it('changes activity tab', () => {
    useWorkspaceStore.getState().setActivityTab('Jobs')
    expect(useWorkspaceStore.getState().activityTab).toBe('Jobs')
  })
})


describe('Log shortcuts', () => {
  it('opens logs for the exact job and task', () => {
    useWorkspaceStore.getState().setAttempt(2)
    useWorkspaceStore.getState().openLogs(
      'test_dag', 'test_run', 'test_task',
    )

    const state = useWorkspaceStore.getState()

    expect(state.activityExpanded).toBe(true)
    expect(state.activityTab).toBe('Technical Logs')
    expect(state.selectedJob).toBe(
      JSON.stringify(['test_dag', 'test_run']),
    )
    expect(state.selectedTask).toBe('test_task')
    expect(state.attempt).toBe(0)
  })
})
