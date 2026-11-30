import type { Agent, EventRecord, Experiment, Metric, Run, StreamEnvelope, WorldState } from './types'

const API_ROOT = '/api/v1'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_ROOT}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    const body = await response.text()
    throw new Error(body || `请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}

export const api = {
  listRuns: () => request<{ items: Run[] }>('/runs'),
  createRun: (payload: Partial<Pick<Run, 'seed' | 'scenario_id' | 'treatment' | 'max_ticks'>>) =>
    request<Run>('/runs', { method: 'POST', body: JSON.stringify(payload) }),
  getRun: (id: string) => request<Run>(`/runs/${encodeURIComponent(id)}`),
  getState: (id: string, tick?: number) =>
    request<WorldState>(`/runs/${encodeURIComponent(id)}/state${tick === undefined ? '' : `?tick=${tick}`}`),
  getAgents: (id: string, tick?: number, offset = 0, limit = 200) => {
    const params = new URLSearchParams({ offset: String(offset), limit: String(limit) })
    if (tick !== undefined) params.set('tick', String(tick))
    return request<{ items: Agent[] }>(`/runs/${encodeURIComponent(id)}/agents?${params}`)
  },
  getMetrics: (id: string, after = -1, limit = 1000) =>
    request<{ items: Metric[] }>(`/runs/${encodeURIComponent(id)}/metrics?after=${after}&limit=${limit}`),
  getEvents: (id: string, through: number, before?: number) => {
    const params = new URLSearchParams({ through_tick: String(through), order: 'desc', limit: '250' })
    if (before !== undefined) params.set('before', String(before))
    return request<{ items: EventRecord[] }>(`/runs/${encodeURIComponent(id)}/events?${params}`)
  },
  getAgent: (runId: string, agentId: string, tick?: number) =>
    request<Agent>(`/runs/${encodeURIComponent(runId)}/agents/${encodeURIComponent(agentId)}${tick === undefined ? '' : `?tick=${tick}`}`),
  advance: (id: string, ticks: number) =>
    request<Run>(`/runs/${encodeURIComponent(id)}/advance`, { method: 'POST', body: JSON.stringify({ ticks }) }),
  command: (id: string, command: 'resume' | 'pause' | 'stop') =>
    request<Run>(`/runs/${encodeURIComponent(id)}/${command}`, { method: 'POST' }),
  listExperiments: () => request<{ items: Experiment[] }>('/experiments'),
  createExperiment: (payload: { replicates: number; seed: number; treatments: string[]; max_ticks?: number }) =>
    request<Experiment>('/experiments', { method: 'POST', body: JSON.stringify(payload) }),
  getExperiment: (id: string) => request<Experiment>(`/experiments/${encodeURIComponent(id)}`),
  exportExperimentUrl: (id: string, format: 'json' | 'csv') =>
    `${API_ROOT}/experiments/${encodeURIComponent(id)}/export?format=${format}`,
}

export function openRunStream(
  runId: string,
  after: number,
  onMessage: (envelope: StreamEnvelope) => void,
  onStatus: (status: 'connected' | 'reconnecting') => void,
) {
  let source: EventSource | null = null
  let timer: number | undefined
  let stopped = false
  let retry = 700

  const connect = () => {
    if (stopped) return
    onStatus('reconnecting')
    source?.close()
    source = new EventSource(`${API_ROOT}/stream?run_id=${encodeURIComponent(runId)}&after=${after}`)
    source.onopen = () => {
      retry = 700
      onStatus('connected')
    }
    source.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data) as StreamEnvelope
        if (event.lastEventId && Number.isSafeInteger(Number(event.lastEventId))) data.cursor = Number(event.lastEventId)
        if (data.run_id !== runId || !Number.isSafeInteger(data.cursor) || data.cursor <= after) return
        after = Math.max(after, data.cursor)
        onMessage(data)
      } catch {
        // Ignore malformed transport notices and keep the stream alive.
      }
    }
    source.onerror = () => {
      source?.close()
      if (!stopped) {
        onStatus('reconnecting')
        timer = window.setTimeout(connect, retry)
        retry = Math.min(8000, retry * 1.8)
      }
    }
  }
  connect()
  return () => {
    stopped = true
    if (timer) window.clearTimeout(timer)
    source?.close()
  }
}
