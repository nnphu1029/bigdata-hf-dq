import {
  LayoutDashboard,
  Layers,
  Database,
  GitMerge,
  ShieldCheck,
  Gauge,
} from 'lucide-react'

export const navigation = [
  {
    label: 'WORKSPACE',
    items: [
      { label: 'Overview', path: '/', icon: LayoutDashboard },
      { label: 'Ingestion', path: '/ingestion', icon: Database },
      { label: 'Harmonization', path: '/harmonization', icon: GitMerge },
      { label: 'Data Quality', path: '/quality', icon: ShieldCheck },
    ],
  },
  {
    label: 'SYSTEM',
    items: [
      { label: 'Data Batches', path: '/batches', icon: Layers },
      { label: 'Benchmark', path: '/benchmark', icon: Gauge },
    ],
  },
]
