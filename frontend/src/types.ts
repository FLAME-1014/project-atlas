export type RunStatus = 'paused' | 'running' | 'stopped' | 'completed' | 'failed'

export interface Run {
  id: string
  seed: number
  scenario_id: string
  treatment: string
  max_ticks: number
  tick: number
  status: RunStatus
  manifest?: Record<string, unknown>
}

export interface District {
  id: string
  name: string
}

export interface Location {
  id: string
  name: string
  district: string
  x: number
  y: number
}

export interface Road {
  source: string
  target: string
  open: boolean
}

export interface Business {
  id: string
  name: string
  location: string
  cash: number
  stock: number
  price: number
}

export interface WorldState {
  tick: number
  districts: District[]
  locations: Location[]
  roads: Road[]
  businesses: Business[]
  [key: string]: unknown
}

export interface Memory {
  event_id: string
  tick: number
  summary: string
}

export interface Relationship {
  target: string
  trust: number
}

export interface Agent {
  id: string
  name: string
  location?: string
  home?: string
  job?: string
  activity?: string
  cash?: number
  hunger?: number
  fatigue?: number
  social?: number
  economic?: number
  memories?: Memory[]
  relationships?: Relationship[]
  [key: string]: unknown
}

export interface Metric {
  tick: number
  population?: number
  businesses?: number
  employment_rate?: number
  mean_hunger?: number
  mean_fatigue?: number
  mean_social?: number
  mean_economic?: number
  mean_price?: number
  shop_stock?: number
  sales_units?: number
  commute_hours?: number
  new_shop_sales?: number
  total_cash?: number
  [key: string]: unknown
}

export interface EventRecord {
  id: string
  tick: number
  kind: string
  actor?: string | null
  location?: string | null
  summary: string
  data?: Record<string, unknown>
  cursor: number
}

export interface StreamEnvelope {
  cursor: number
  run_id: string
  tick: number
  kind: string
  data: Record<string, unknown>
}

export interface ExperimentPair {
  treatment: string
  seed: number
  baseline_id?: string
  intervention_id?: string
  pre_equal?: boolean | null
  baseline?: Record<string, number>
  intervention?: Record<string, number>
  delta?: Record<string, number>
}

export interface AcceptedStudyResult {
  pairs: number
  mean_delta: number
  sample_sd: number | null
  seed_deltas: Array<{ seed: number; delta: number }>
}

export interface AcceptedStudy {
  title: string
  batch_id: string
  scenario_id: string
  seeds: number[]
  horizon_ticks: number
  intervention_start_tick: number
  intervention_end_tick_exclusive: number
  results_tick: number
  treatments: Record<string, { label: string; description: string }>
  outcomes: string[]
  results: Record<string, Record<string, AcceptedStudyResult>>
  audit: {
    completed_runs: number
    paired_comparisons: number
    pre_period_equal_pairs: number
    pre_period_snapshots_per_pair: number
    snapshots_audited: number
    events_audited: number
    simulated_hours: number
    database_sha256: string
    source_artifacts: Record<string, string>
  }
}

export interface Experiment {
  id: string
  status: string
  replicates: number
  seed: number
  treatments: string[]
  completed_runs: number
  total_runs: number
  progress_percent?: number
  max_ticks?: number
  current_run?: { id: string; tick: number; max_ticks: number } | null
  disclaimer?: string
  pairs?: ExperimentPair[]
  summary?: Record<string, Record<string, { mean: number; sd: number | null }>>
  error?: string | null
}
