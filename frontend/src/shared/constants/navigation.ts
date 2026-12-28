import {
  LayoutDashboard,
  Layers,
  Database,
  GitMerge,
  ShieldCheck,
  Wrench,
  Award,
  Activity,
  Gauge,
} from 'lucide-react'

export const navigation = [
  {
    label: 'WORKSPACE',
    items: [
      { label: 'Overview', path: '/', icon: LayoutDashboard },
      { label: 'Data Batches', path: '/batches', icon: Layers },
    ],
  },
  {
    label: 'DATA PIPELINE',
    items: [
      { label: 'Ingestion', path: '/ingestion', icon: Database },
      { label: 'Harmonization', path: '/harmonization', icon: GitMerge },
      { label: 'Data Quality', path: '/quality', icon: ShieldCheck },
      { label: 'Correction', path: '/correction', icon: Wrench },
      { label: 'Gold Registry', path: '/gold', icon: Award },
    ],
  },
  {
    label: 'SYSTEM',
    items: [
      { label: 'System Monitor', path: '/system', icon: Activity },
      { label: 'Benchmark', path: '/benchmark', icon: Gauge },
    ],
  },
]
