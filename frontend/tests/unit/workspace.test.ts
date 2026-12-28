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
