import { create } from 'zustand'
import { persist, createJSONStorage } from 'zustand/middleware'
import type { ApprovalReceipt } from '../features/harmonization/review'
import type { HarmonizationRun } from '../api/services/harmonization'

interface SilverExecution {
  run: HarmonizationRun
  attemptId: string
}

interface HarmonizationState {
  approvals: Record<string, ApprovalReceipt>
  executions: Record<string, SilverExecution>

  saveApproval: (
    key: string,
    receipt: ApprovalReceipt,
  ) => void

  saveExecution: (
    key: string,
    execution: SilverExecution,
  ) => void
}

export const useHarmonizationStore =
  create<HarmonizationState>()(
    persist(
      set => ({
        approvals: {},
        executions: {},

        saveApproval: (key, receipt) => set(state => ({
          approvals: {
            ...state.approvals,
            [key]: receipt,
          },
        })),

        saveExecution: (key, execution) => set(state => ({
          executions: {
            ...state.executions,
            [key]: execution,
          },
        })),
      }),
      {
        name: 'medharmoniq-harmonization-v1',
        storage: createJSONStorage(() => sessionStorage),
        partialize: state => ({
          approvals: state.approvals,
          executions: state.executions,
        }),
      },
    ),
  )
