import { create } from 'zustand'
import { persist, createJSONStorage } from 'zustand/middleware'
import type { IngestionResponse } from '../api/services/ingestion'

interface IngestionState {
  run: IngestionResponse | null
  setRun: (run: IngestionResponse | null) => void
}

export const useIngestionStore = create<IngestionState>()(
  persist(
    set => ({
      run: null,
      setRun: run => set({ run }),
    }),
    {
      name: 'medharmoniq-ingestion-v1',
      storage: createJSONStorage(() => sessionStorage),
      partialize: state => ({ run: state.run }),
    },
  ),
)
