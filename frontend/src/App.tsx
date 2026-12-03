import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, openRunStream } from './api'
import acceptedStudyData from './data/validated-study.json'
import type { AcceptedStudy, Agent, Business, EventRecord, Experiment, Location as WorldLocation, Metric, Run, RunStatus, WorldState } from './types'

type Mode = 'field' | 'research'
type MapView = 'scene' | 'network'
type IconName = 'map' | 'chart' | 'play' | 'pause' | 'stop' | 'plus' | 'refresh' | 'clock' | 'users' | 'store' | 'route' | 'chevron' | 'close' | 'signal' | 'search' | 'flask' | 'arrow' | 'sun' | 'moon'

function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  const paths: Record<IconName, string> = {
    map: 'M3 5.5 8 3l8 3 5-2.5v15L16 21l-8-3-5 2.5v-15Zm5 0v12.5m8-11v12.5',
    chart: 'M4 19V5m0 14h17M7 16l3-4 3 2 5-7',
    play: 'm8 5 10 7-10 7V5Z',
    pause: 'M8 5v14M16 5v14',
    stop: 'M6 6h12v12H6z',
    plus: 'M12 5v14M5 12h14',
    refresh: 'M20 11a8 8 0 0 0-14.9-3.9L3 10m0-4v4h4M4 13a8 8 0 0 0 14.9 3.9L21 14m0 4v-4h-4',
    clock: 'M12 7v5l3 2m6-2a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z',
    users: 'M16 20v-1.4a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4V20m6-9a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm6-5a3 3 0 0 1 2 5.5M17 14.6a4 4 0 0 1 4 4V20',
    store: 'M4 10v10h16V10M3 10l2-6h14l2 6M3 10a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0',
    route: 'M5 19a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm14-8a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM5 16c7 0 5-8 14-8',
    chevron: 'm7 9 5 5 5-5',
    close: 'm6 6 12 12M18 6 6 18',
    signal: 'M4 18v-2m4 2v-5m4 5V9m4 9V6m4 12V3',
    search: 'm20 20-4.5-4.5m2.5-5.5a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z',
    flask: 'M9 3h6m-5 0v6l-5.2 8.6A2 2 0 0 0 6.5 21h11a2 2 0 0 0 1.7-3.4L14 9V3M8 16h8',
    arrow: 'M5 12h14m-6-6 6 6-6 6',
    sun: 'M12 3v2m0 14v2M5.6 5.6l1.4 1.4m10 10 1.4 1.4M3 12h2m14 0h2M5.6 18.4 7 17m10-10 1.4-1.4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
    moon: 'M20 15.2A8.5 8.5 0 0 1 8.8 4 8.5 8.5 0 1 0 20 15.2Z',
  }
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>
}

const statusText: Record<RunStatus, string> = { paused: '已暂停', running: '运行中', stopped: '已停止', completed: '已完成', failed: '失败' }
const statusTone: Record<RunStatus, string> = { paused: 'paused', running: 'running', stopped: 'stopped', completed: 'complete', failed: 'failed' }
const treatmentName: Record<string, string> = { baseline: '基线', food_shortage: '食物短缺', road_closure: '道路封闭', new_shop: '新商店' }
const acceptedStudy = acceptedStudyData as AcceptedStudy
const locationName: Record<string, string> = {
  port_gate: '港口入口', warehouse_row: '仓库街', dock: '老码头',
  north_homes: '北岸住区', town_park: '镇中心公园', south_homes: '南岸住区',
  market_square: '集市广场', high_street: '主街', cafe_lane: '咖啡巷', south_market: '南集市',
}
const districtName: Record<string, string> = { port: '港区', residential: '生活区', market: '市场区' }
const jobName: Record<string, string> = { Shopkeeper: '杂货店店员', Cook: '厨师', WarehouseWorker: '仓库工人', Repairer: '维修工', Clerk: '店铺职员', Manager: '店铺经理', Unemployed: '暂未就业' }
const districtBoundary: Record<string, { left: number; top: number; width: number; height: number }> = {
  port: { left: 3, top: 48, width: 20, height: 42 },
  residential: { left: 32, top: 12, width: 17, height: 54 },
  market: { left: 57, top: 20, width: 25, height: 48 },
}
const sceneDistrictBoundary: typeof districtBoundary = {
  port: { left: 13, top: 15, width: 20, height: 43 },
  residential: { left: 35, top: 40, width: 20, height: 55 },
  market: { left: 50, top: 38, width: 29, height: 50 },
}
// Percentages in the image frame, projected from the lane endpoints in scripts/render_harbor_scene.py.
const sceneLocationPositions: Record<string, { x: number; y: number }> = {
  port_gate: { x: 19.6, y: 54.3 }, warehouse_row: { x: 26.8, y: 34.7 }, dock: { x: 16.7, y: 21 },
  north_homes: { x: 41.3, y: 87.6 }, town_park: { x: 44.9, y: 74.8 }, south_homes: { x: 44.9, y: 44.5 },
  market_square: { x: 60.1, y: 61.1 }, high_street: { x: 70.3, y: 67 }, cafe_lane: { x: 63.8, y: 79.7 }, south_market: { x: 57.2, y: 43.5 },
}

const outcomeMeta: Record<string, { label: string; unit: string; digits: number }> = {
  employment_rate: { label: '就业率', unit: '百分点', digits: 2 },
  mean_hunger: { label: '平均饥饿', unit: '分', digits: 1 },
  mean_fatigue: { label: '平均疲劳', unit: '分', digits: 1 },
  mean_social: { label: '平均社交', unit: '分', digits: 1 },
  mean_economic: { label: '经济状态', unit: '分', digits: 2 },
  mean_price: { label: '平均价格', unit: '分', digits: 2 },
  shop_stock: { label: '商店库存', unit: '件', digits: 1 },
  sales_units: { label: '累计销量', unit: '件', digits: 1 },
  commute_hours: { label: '累计通勤', unit: '小时', digits: 1 },
  new_shop_sales: { label: '新店销量', unit: '件', digits: 1 },
  total_cash: { label: '全镇总现金', unit: '分', digits: 1 },
}

const num = (value: unknown, fallback = 0) => typeof value === 'number' && Number.isFinite(value) ? value : fallback
const percent = (value: unknown) => `${Math.round(num(value) * 100)}%`
const money = (value: unknown) => `¥${(num(value) / 100).toFixed(2)}`
const tickLabel = (tick: number) => {
  const day = Math.floor(tick / 24) + 1
  const hour = tick % 24
  return `第 ${day} 天 · ${String(hour).padStart(2, '0')}:00`
}
const shortId = (id?: string) => id ? id.slice(0, 8) : '—'
const residentName = (name: string) => name.replace(/^(?:Resident\s+|resident_)(\d+)$/, '镇民 $1')
const placeName = (id?: string | null) => id ? locationName[id] ?? id : ''
const activityName = (activity?: string) => ({ working: '在工作', travelling: '在出行', eating: '在用餐', resting: '在休息', arrived: '刚抵达', stranded: '暂时滞留', food_insecure: '暂缺食物' }[activity ?? ''] ?? activity ?? '活动未知')
const displayJob = (job?: string) => job ? jobName[job.replaceAll(' ', '')] ?? jobName[job] ?? job : '暂无职业'
const memoryDescription = (summary: string) => summary
  .replace(/^(Resident \d+) works an hour\.$/, '$1工作了一小时。')
  .replace(/^(Resident \d+) buys and eats food\.$/, '$1买下食物并用餐。')
  .replace(/^(Resident \d+) talks with (Resident \d+)\.$/, '$1和$2交谈。')
  .replace(/^(Resident \d+) receives daily pay\.$/, '$1收到当天工资。')
const eventDescription = (event: EventRecord, peopleById: Map<string, Agent>, businessesById: Map<string, Business>) => {
  const resident = event.actor ? peopleById.get(event.actor) : undefined
  const place = placeName(event.location)
  const nameFromEvent = event.summary.match(/^Resident \d+/)?.[0]
  const who = residentName(resident?.name ?? nameFromEvent ?? '居民')
  const business = event.actor ? businessesById.get(event.actor) : undefined
  const target = typeof event.data?.target === 'string' ? peopleById.get(event.data.target) : undefined
  if (event.kind === 'work_completed') return `${who}在${place}工作一小时`
  if (event.kind === 'item_purchased') return `${who}在${place}买下食物并用餐`
  if (event.kind === 'resident_arrived') return `${who}抵达${place}`
  if (event.kind === 'wage_paid') return `${who}收到当天工资`
  if (event.kind === 'relationship_changed') return `${who}在${place}与${target ? residentName(target.name) : '另一位居民'}交谈`
  if (event.kind === 'inventory_changed' && business && typeof event.data?.delta === 'number') return `${business.name}在${place}补充 ${event.data.delta} 件食品`
  if (event.kind === 'action_rejected') return `${who}在${place}未能完成行动`
  if (event.kind === 'business_opened' && business) return `${business.name}在${place}开门营业`
  if (event.kind === 'road_closure_started') return '港区通往集市的主干道开始封闭'
  if (event.kind === 'road_closure_ended') return '港区通往集市的主干道重新开放'
  if (event.kind === 'supply_shortage_started' && typeof event.data?.units_per_shop === 'number') return `食品补货量开始受到限制，每店每次最多 ${event.data.units_per_shop} 件`
  if (event.kind === 'supply_shortage_ended') return '食品补货恢复正常'
  return event.summary
}
const formatOutcome = (key: string, value: number, signed = false) => {
  const prefix = signed && value > 0 ? '+' : ''
  if (key === 'employment_rate') return `${prefix}${(value * 100).toFixed(2)} 个百分点`
  if (key === 'mean_price') return `${prefix}¥${(value / 100).toFixed(2)}`
  if (key === 'total_cash') return `${prefix}¥${(value / 100).toFixed(2)}`
  return `${prefix}${value.toFixed(outcomeMeta[key]?.digits ?? 2)} ${outcomeMeta[key]?.unit ?? ''}`.trim()
}

function EmptyState({ title, body, action }: { title: string; body: string; action?: React.ReactNode }) {
  return <div className="empty-state"><div className="empty-mark"><Icon name="route" size={20} /></div><strong>{title}</strong><p>{body}</p>{action}</div>
}

function StatusPill({ status }: { status: RunStatus }) {
  return <span className={`status-pill ${statusTone[status]}`}><span className="status-dot" />{statusText[status]}</span>
}

function MetricCard({ label, value, note, accent = 'blue' }: { label: string; value: string; note?: string; accent?: string }) {
  return <article className={`metric-card accent-${accent}`}><div className="metric-label">{label}</div><div className="metric-value">{value}</div>{note && <div className="metric-note">{note}</div>}</article>
}

function MiniTrend({ values, color = '#80b7c8' }: { values: number[]; color?: string }) {
  if (!values.length) return <div className="mini-trend empty">等待数据</div>
  const max = Math.max(...values)
  const min = Math.min(...values)
  const spread = max - min || 1
  const points = values.map((value, index) => `${(index / Math.max(values.length - 1, 1)) * 100},${34 - ((value - min) / spread) * 28}`).join(' ')
  return <svg className="mini-trend" viewBox="0 0 100 38" preserveAspectRatio="none" aria-hidden="true"><polyline points={points} fill="none" stroke={color} strokeWidth="2.2" vectorEffect="non-scaling-stroke" /></svg>
}

function RunPicker({ runs, selectedId, onSelect, onCreate }: { runs: Run[]; selectedId: string; onSelect: (id: string) => void; onCreate: () => void }) {
  return <aside className="run-picker">
    <div className="picker-head"><div><span className="eyebrow">Project ATLAS · 云港镇</span><h2>运行列表</h2></div><button className="icon-button" onClick={onCreate} aria-label="新建运行"><Icon name="plus" /></button></div>
    <div className="picker-sub">可审计的合成社会模拟 · 本地运行</div>
    <div className="run-list">
      {runs.length === 0 ? <EmptyState title="还没有运行" body="创建一个运行来开始观察港湾小镇。" action={<button className="button button-primary small" onClick={onCreate}><Icon name="plus" size={15} />新建运行</button>} /> :
        runs.map((item) => <button className={`run-row ${item.id === selectedId ? 'selected' : ''}`} onClick={() => onSelect(item.id)} key={item.id}>
          <div className="run-row-top"><span className="run-label">RUN {shortId(item.id)}</span><StatusPill status={item.status} /></div>
          <div className="run-treatment">{treatmentName[item.treatment] ?? item.treatment}</div>
          <div className="run-meta"><span>seed {item.seed}</span><span>{item.tick}/{item.max_ticks} h</span></div>
          <div className="run-progress"><i style={{ width: `${Math.min(100, (item.tick / Math.max(1, item.max_ticks)) * 100)}%` }} /></div>
        </button>)
      }
    </div>
    <div className="picker-foot"><span className="live-led" />数据服务已连接<span className="service-url">127.0.0.1:8765</span></div>
  </aside>
}

function MapPanel({ world, agents, selectedAgentId, selectedAgent, onSelectAgent, mapView, onMapViewChange }: { world: WorldState | null; agents: Agent[]; selectedAgentId?: string; selectedAgent?: Agent; onSelectAgent: (id: string) => void; mapView: MapView; onMapViewChange: (view: MapView) => void }) {
  const [openLocation, setOpenLocation] = useState<{ id: string; tick: number }>()
  const [locationPanelPosition, setLocationPanelPosition] = useState<{ left: number; top: number }>()
  const locationDetails = useRef<HTMLDivElement>(null)
  const locationTrigger = useRef<HTMLButtonElement | null>(null)
  const openLocationId = openLocation?.tick === world?.tick ? openLocation?.id : undefined
  useEffect(() => setOpenLocation(undefined), [world?.tick])
  useEffect(() => {
    if (!openLocationId) return
    const closeOutsidePanel = (event: PointerEvent) => {
      if (!(event.target instanceof Element)) return
      if (event.target.closest('.map-canvas') || event.target.closest('.location-people')) return
      setOpenLocation(undefined)
      setLocationPanelPosition(undefined)
    }
    window.addEventListener('pointerdown', closeOutsidePanel)
    return () => window.removeEventListener('pointerdown', closeOutsidePanel)
  }, [openLocationId])
  useEffect(() => {
    if (!openLocationId) return
    const positionPanel = () => {
      const trigger = locationTrigger.current?.getBoundingClientRect()
      const panel = locationDetails.current
      if (!trigger || !panel) return
      const bounds = panel.getBoundingClientRect()
      const left = Math.max(12, Math.min(trigger.left + (trigger.width - bounds.width) / 2, window.innerWidth - bounds.width - 12))
      const below = trigger.bottom + 10
      const top = below + bounds.height <= window.innerHeight - 12
        ? below
        : Math.max(12, trigger.top - bounds.height - 10)
      setLocationPanelPosition({ left, top })
    }
    positionPanel()
    locationDetails.current?.focus({ preventScroll: true })
    window.addEventListener('resize', positionPanel)
    window.addEventListener('scroll', positionPanel, true)
    return () => {
      window.removeEventListener('resize', positionPanel)
      window.removeEventListener('scroll', positionPanel, true)
    }
  }, [openLocationId])
  const closeLocation = () => {
    setOpenLocation(undefined)
    setLocationPanelPosition(undefined)
    locationTrigger.current?.focus({ preventScroll: false })
  }
  const locations = world?.locations ?? []
  const locationById = useMemo(() => new Map(locations.map((loc) => [loc.id, loc])), [locations])
  const peopleAt = useMemo(() => {
    const map = new Map<string, Agent[]>()
    agents.forEach((agent) => { if (agent.location) map.set(agent.location, [...(map.get(agent.location) ?? []), agent]) })
    return map
  }, [agents])
  const districtCounts = agents.reduce<Record<string, number>>((counts, agent) => {
    const district = locationById.get(agent.location ?? '')?.district
    if (district) counts[district] = (counts[district] ?? 0) + 1
    return counts
  }, {})
  const activityCounts = agents.reduce<Record<string, number>>((counts, agent) => {
    const activity = agent.activity ?? 'unknown'
    counts[activity] = (counts[activity] ?? 0) + 1
    return counts
  }, {})
  const activeTravel = activityCounts.travelling ?? 0
  const activeWork = activityCounts.working ?? 0
  const activeMeals = activityCounts.eating ?? 0
  const businesses = world?.businesses ?? []
  const openRoads = world?.roads?.filter((road) => road.open).length ?? 0
  const selectedLocation = locations.find((location) => location.id === openLocationId)
  const selectedLocationPeople = selectedLocation ? peopleAt.get(selectedLocation.id) ?? [] : []
  const selectedLocationBusinesses = businesses.filter((business) => business.location === openLocationId)
  const mapPosition = (location: WorldLocation) => mapView === 'scene'
    ? sceneLocationPositions[location.id] ?? location
    : location
  return <section className="panel map-panel">
    <div className="panel-head scene-panel-head"><div><h3>云港镇 · 第 {Math.floor((world?.tick ?? 0) / 24) + 1} 天</h3><p>T{world?.tick ?? 0} · {String((world?.tick ?? 0) % 24).padStart(2, '0')}:00</p></div><div className="map-tools"><span className="scene-disclaimer">模型构想 · 合成画面</span><div className="map-switcher" role="group" aria-label="场景显示方式"><button className={mapView === 'scene' ? 'active' : ''} onClick={() => onMapViewChange('scene')} aria-pressed={mapView === 'scene'}>场景</button><button className={mapView === 'network' ? 'active' : ''} onClick={() => onMapViewChange('network')} aria-pressed={mapView === 'network'}>路网</button></div></div></div>
    {!world ? <EmptyState title="地图尚未载入" body="选择一个运行后，这里会显示模型定义的道路、地点和居民位置。" /> :
      <div className={`map-canvas ${mapView === 'scene' ? 'scene-view' : 'network-view'}`} role="group" aria-label={`云港镇${mapView === 'scene' ? '场景模型图' : '空间路网图'}，居民、地点、商店与道路均来自模拟 T${world?.tick} 快照`}>
        {world.districts.map((district) => {
          const boundary = (mapView === 'scene' ? sceneDistrictBoundary : districtBoundary)[district.id]
          return boundary && <span key={district.id} className={`district-marker district-${district.id}`} style={{ left: `${boundary.left}%`, top: `${boundary.top}%`, width: `${boundary.width}%`, height: `${boundary.height}%` }} />
        })}
        <div className="scene-overlay" aria-hidden="true"><span>云港镇 · 合成场景图</span><span>沿岸聚落</span></div>
        <svg className="roads-layer" viewBox="0 0 100 100" preserveAspectRatio="none" aria-label="港湾道路">
          {world.roads?.map((road) => {
            const a = locationById.get(road.source); const b = locationById.get(road.target)
            if (!a || !b) return null
            const start = mapPosition(a)
            const end = mapPosition(b)
            return <line key={`${road.source}-${road.target}`} x1={start.x} y1={start.y} x2={end.x} y2={end.y} className={road.open ? 'road-open' : 'road-closed'} />
          })}
        </svg>
        {locations.map((loc) => {
          const locationPeople = peopleAt.get(loc.id) ?? []
          const selectedHere = locationPeople.some((person) => person.id === selectedAgentId)
          const locationBusinesses = businesses.filter((business) => business.location === loc.id)
          const showPeople = openLocationId === loc.id
          const position = mapPosition(loc)
          return <div className={`map-location ${selectedHere ? 'has-selection' : ''}`} key={loc.id} data-location={loc.id} style={{ left: `${position.x}%`, top: `${position.y}%` }}>
            <button className="map-node" onClick={(event) => {
              locationTrigger.current = event.currentTarget
              setLocationPanelPosition(undefined)
              setOpenLocation(showPeople ? undefined : { id: loc.id, tick: world.tick })
            }} aria-expanded={showPeople} aria-controls={showPeople ? 'location-people' : undefined} aria-label={`${placeName(loc.id)}，${locationPeople.length} 位居民，${locationBusinesses.length} 家商店`} title={`${placeName(loc.id)} · ${districtName[loc.district] ?? loc.district}`}>
              <span className="location-pin" /><span className="location-name">{placeName(loc.id)}</span>
              {locationPeople.length > 0 && <span className="person-count">{locationPeople.length}<span className="sr-only">位居民</span></span>}
            </button>
            {locationBusinesses.length > 0 && <span className="shop-mark" title={`${locationBusinesses.map((shop) => shop.name).join('、')} · 共 ${locationBusinesses.length} 家`}><Icon name="store" size={12} /><span>{locationBusinesses.length > 1 ? locationBusinesses.length : ''}</span></span>}
          </div>
        })}
        <div className="map-caption">地点人数来自所选快照 · 点选地点查看</div>
      </div>
    }
    {selectedLocation && createPortal(<div className="location-people" id="location-people" ref={locationDetails} style={{ left: locationPanelPosition?.left ?? 12, top: locationPanelPosition?.top ?? 12, visibility: locationPanelPosition ? 'visible' : 'hidden' }} tabIndex={-1} role="group" aria-labelledby="location-people-heading" onKeyDown={(event) => { if (event.key === 'Escape') closeLocation() }}>
      <div className="location-people-heading"><strong id="location-people-heading">{placeName(selectedLocation.id)} · {selectedLocationPeople.length} 位居民 · {selectedLocationBusinesses.length} 家商店</strong><button className="icon-button" onClick={closeLocation} aria-label="关闭地点居民列表"><Icon name="close" size={15} /></button></div>
      {selectedLocationPeople.map((person) => <button key={person.id} data-resident={person.id} className={person.id === selectedAgentId ? 'selected' : ''} onClick={() => { onSelectAgent(person.id); closeLocation() }}><span>{residentName(person.name)}</span><small>{activityName(person.activity)}</small></button>)}
      {selectedLocationPeople.length === 0 && <span className="location-empty">此刻无人停留</span>}
      {selectedLocationBusinesses.map((business) => <span className="location-business" key={business.id}><Icon name="store" size={13} />{business.name} · 库存 {business.stock} 件</span>)}
    </div>, document.body)}
    {world && <div className="scene-story"><div className="story-activity"><strong>镇上此刻</strong><span>{activeWork} 位居民在工作</span><i /><span>{activeTravel} 位居民在出行</span><i /><span>{activeMeals} 位居民在用餐</span></div><div className="district-summary">{(world.districts ?? []).map((district) => <span key={district.id}><b>{districtName[district.id] ?? district.name}</b> {districtCounts[district.id] ?? 0} 位</span>)}<span><b>通行道路</b> {openRoads}/{world.roads?.length ?? 0}</span><span><b>营业商店</b> {world.businesses?.length ?? 0} 家</span></div></div>}
    {selectedAgent && <div className="scene-selection"><span>正在追踪</span><strong>{residentName(selectedAgent.name)}</strong><span>{activityName(selectedAgent.activity)} · {placeName(selectedAgent.location)}</span></div>}
  </section>
}

function Timeline({ runId, reviewTick, agents, businesses, onReview }: { runId: string; reviewTick: number; agents: Agent[]; businesses: Business[]; onReview: (tick: number) => void }) {
  const [pages, setPages] = useState<number[]>([])
  const [events, setEvents] = useState<EventRecord[]>([])
  const [pending, setPending] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setPending(true); setError('')
    api.getEvents(runId, reviewTick, pages.at(-1)).then(response => {
      if (active) setEvents(response.items)
    }).catch(caught => { if (active) setError(String(caught)) }).finally(() => { if (active) setPending(false) })
    return () => { active = false }
  }, [runId, reviewTick, pages])
  const oldest = events.at(-1)?.cursor ?? 0
  const peopleById = useMemo(() => new Map(agents.map((agent) => [agent.id, agent])), [agents])
  const businessesById = useMemo(() => new Map(businesses.map((business) => [business.id, business])), [businesses])
  const eventActor = (event: EventRecord) => event.actor
    ? residentName(peopleById.get(event.actor)?.name ?? businessesById.get(event.actor)?.name ?? event.actor)
    : '系统'
  return <section className="panel timeline-panel">
    <div className="panel-head"><div><span className="eyebrow">镇上纪事</span><h3>此刻发生的事</h3></div><span className="mono muted" aria-live="polite">{pending ? '读取中…' : `第 ${pages.length + 1} 页 · ${events.length} 条`}</span></div>
    <p className="timeline-provenance">模型事件日志 · 点击故事回到发生的时刻</p>
    {error && <p role="alert">{error}</p>}
    {!pending && !events.length ? <EmptyState title="此时段没有事件" body="前进一个小时，或把时间轴拖到有记录的时刻。" /> : <div className="timeline" key={pages.length}>{events.map(event => <div className="timeline-entry" key={event.id}><button className="timeline-item" data-cursor={event.cursor} onClick={() => onReview(event.tick)} title={`回看 T${event.tick}`}><span className="timeline-time">{String(event.tick % 24).padStart(2, '0')}:00</span><span className="timeline-line" /><span className="timeline-copy"><strong>{eventDescription(event, peopleById, businessesById)}</strong><small>{placeName(event.location) || '小镇记录'} · 第 {Math.floor(event.tick / 24) + 1} 天</small></span></button><details className="timeline-source"><summary>模型记录</summary><p><code>{event.kind}</code> · {eventActor(event)} · {placeName(event.location) || '位置未记录'}</p><p>{event.summary}</p></details></div>)}</div>}
    <nav className="event-pages" aria-label="事件分页"><button className="button button-quiet" disabled={!pages.length || pending} onClick={() => setPages(pages.slice(0, -1))}>较新事件</button><button className="button button-quiet" disabled={oldest <= 1 || pending} onClick={() => setPages([...pages, oldest])}>更早事件</button></nav>
  </section>
}

function ResidentPanel({ agent, snapshotTick, onClose }: { agent?: Agent; snapshotTick: number; onClose: () => void }) {
  const panel = <section className={`panel resident-panel ${agent ? '' : 'resident-empty'}`}>
    <div className="panel-head"><div><span className="eyebrow">{agent ? `合成居民 · ${agent.id.slice(0, 6)}` : '观察对象'}</span><h3>{agent ? residentName(agent.name) : '居民档案'}</h3></div>{agent && <button className="icon-button" onClick={onClose} aria-label="关闭居民档案"><Icon name="close" /></button>}</div>
    {agent ? <><div className="resident-role"><span className="avatar">{residentName(agent.name).slice(-1)}</span><div><strong>{activityName(agent.activity)}</strong><p>{displayJob(agent.job)} · {placeName(agent.location)}</p></div></div>
    <div className="agent-metrics"><div><span>饥饿</span><b>{Math.round(num(agent.hunger))}</b></div><div><span>疲劳</span><b>{Math.round(num(agent.fatigue))}</b></div><div><span>社交</span><b>{Math.round(num(agent.social))}</b></div><div><span>经济</span><b>{Math.round(num(agent.economic))}</b></div></div>
    <div className="subsection"><div className="subsection-title">记忆 <span>{agent.memories?.length ?? 0}</span></div>{agent.memories?.length ? <div className="memory-list">{agent.memories.slice(-4).reverse().map((memory) => <div className="memory" key={`${memory.event_id}-${memory.tick}`}><span className="memory-tick">T{memory.tick}</span><span>{memoryDescription(memory.summary)}</span></div>)}</div> : <p className="muted small-copy">此时还没有可见记忆。</p>}</div>
    <div className="subsection"><div className="subsection-title">关系 <span>{agent.relationships?.length ?? 0}</span></div>{agent.relationships?.length ? <div className="relationship-list">{agent.relationships.slice(0, 5).map((relationship) => <div className="relationship" key={relationship.target}><span>{residentName(relationship.target)}</span><div className="trust-bar"><i style={{ width: `${Math.max(0, Math.min(100, relationship.trust * 100))}%` }} /></div><small>{relationship.trust.toFixed(2)}</small></div>)}</div> : <p className="muted small-copy">此时还没有关系记录。</p>}</div></> : <EmptyState title="选择一位居民" body="在地图上点击居民，查看他的记忆、关系和当前活动。" />}
  </section>
  if (agent) return <div key={`${agent.id}:${snapshotTick}`} className="resident-history" data-tick={snapshotTick}>{panel}<span className="resident-history-note">居民档案 · 模拟 T{snapshotTick} 快照</span></div>
  return panel
}

function FieldView({ world, agents, runId, reviewTick, selectedAgent, selectedAgentId, mapView, onMapViewChange, onSelectAgent, onCloseAgent, onReview }: { world: WorldState | null; agents: Agent[]; runId: string; reviewTick: number; selectedAgent?: Agent; selectedAgentId?: string; mapView: MapView; onMapViewChange: (view: MapView) => void; onSelectAgent: (id: string) => void; onCloseAgent: () => void; onReview: (tick: number) => void }) {
  return <div className="field-grid"><div className="field-main"><MapPanel world={world} agents={agents} selectedAgent={selectedAgent} selectedAgentId={selectedAgentId} mapView={mapView} onMapViewChange={onMapViewChange} onSelectAgent={onSelectAgent} />{runId && <Timeline key={`${runId}:${reviewTick}`} runId={runId} reviewTick={reviewTick} agents={agents} businesses={world?.businesses ?? []} onReview={onReview} />}</div><ResidentPanel agent={selectedAgent} snapshotTick={reviewTick} onClose={onCloseAgent} /></div>
}

function ResearchView({ metrics, experiments, onCreateExperiment, selectedExperiment, onSelectExperiment, onRefreshExperiment }: { metrics: Metric[]; experiments: Experiment[]; onCreateExperiment: () => void; selectedExperiment?: Experiment; onSelectExperiment: (id: string) => void; onRefreshExperiment: (id: string) => void }) {
  const latest = metrics.at(-1)
  const values = (key: keyof Metric) => metrics.slice(-36).map((metric) => num(metric[key]))
  const metricRows = [
    ['平均饥饿', 'mean_hunger', 'blue'], ['平均疲劳', 'mean_fatigue', 'amber'], ['社会性', 'mean_social', 'teal'], ['平均价格', 'mean_price', 'violet'],
  ] as const
  const validation = acceptedStudy.audit
  return <div className="research-view">
    <div className="research-summary">
      <div className="research-intro"><span className="eyebrow">Harbor Town · 已验收研究</span><h2>短期干预对供应与交易的影响</h2><p>同一随机种子分别运行基线和干预情景，比较 30 天终点差值；先核对干预前配对，再解释结果。</p></div>
      <a className="button button-quiet study-source-link" href="/research/accepted-study.json" download="harbor-town-accepted-study.json">下载研究数据</a>
    </div>
    <section className="panel study-design-panel" aria-labelledby="study-design-heading">
      <div className="panel-head"><div><span className="eyebrow">实验设计</span><h3 id="study-design-heading">对照组、重复与干预窗口</h3></div><span className="panel-note">场景 {acceptedStudy.scenario_id}</span></div>
      <div className="design-facts"><div><span>配对种子</span><strong>10 组 · {acceptedStudy.seeds[0]}–{acceptedStudy.seeds.at(-1)}</strong></div><div><span>每个世界</span><strong>720 小时 · 30 天</strong></div><div><span>总运行</span><strong>{validation.completed_runs} 个</strong></div><div><span>结果读取</span><strong>T{acceptedStudy.results_tick} 终点</strong></div></div>
      <div className="intervention-timeline" aria-label="实验干预时间线">
        <div className="timeline-axis"><span>T0 · 基线期</span><span>第 8 天开始干预 · T169</span><span>第 15 天解除 · T337</span><span>T720 · 结果点</span></div>
        <div className="timeline-track"><span className="timeline-baseline" /><span className="timeline-intervention" /><span className="timeline-observation" /><i className="timeline-start-marker" /><i className="timeline-end-marker" /><i className="timeline-result-marker" /></div>
        <div className="timeline-legend"><span>基线与配对核验期</span><span>7 天干预期</span><span>解除后的追踪期</span></div>
      </div>
      <div className="treatment-grid">{Object.entries(acceptedStudy.treatments).map(([id, item]) => <article className="treatment-card" key={id}><span>{item.label}</span><p>{item.description}</p></article>)}</div>
    </section>
    <section className="panel accepted-results-panel" aria-labelledby="accepted-results-heading">
      <div className="panel-head"><div><span className="eyebrow">已验收配对结果</span><h3 id="accepted-results-heading">干预组减基线组 · T720</h3></div><span className="panel-note">均值 ± 配对差样本 SD</span></div>
      <div className="results-callouts"><article><span>食品短缺</span><strong>库存 −49.6 件</strong><small>销量 +50.6 件</small></article><article><span>新商店进入</span><strong>新店销量 +15.5 件</strong><small>全镇库存 +80.5 件</small></article><article><span>道路封闭</span><strong>终点差值均为 0</strong><small>仅描述 T720，不能代表过程无影响</small></article></div>
      <div className="result-table-wrap"><table className="result-table"><caption>每个处理组包含 10 个同 seed 配对；终点指标以干预值减基线值计算。</caption><thead><tr><th scope="col">指标</th>{Object.entries(acceptedStudy.treatments).map(([id, treatment]) => <th scope="col" key={id}>{treatment.label}</th>)}</tr></thead><tbody>{acceptedStudy.outcomes.map((key) => <tr key={key}><th scope="row">{outcomeMeta[key]?.label ?? key}<small>{outcomeMeta[key]?.unit}</small></th>{Object.keys(acceptedStudy.treatments).map((treatment) => {
        const result = acceptedStudy.results[treatment][key]
        return <td key={treatment}><strong>{result.mean_delta > 0 ? '+' : ''}{result.mean_delta.toFixed(outcomeMeta[key]?.digits ?? 2)}</strong><small>± {result.sample_sd?.toFixed(outcomeMeta[key]?.digits ?? 2) ?? '不适用'} · n={result.pairs}</small></td>
      })}</tr>)}</tbody></table></div>
      <p className="study-interpretation"><strong>读结果时注意：</strong>食品与道路干预只在第 8–14 天生效，T720 是干预结束很久之后的终点读数。终点归零只说明该时点的指标差为零；要评估短时影响，还需查看干预窗口内的轨迹。此合成模型不支持现实预测，也没有做统计显著性检验。</p>
    </section>
    <section className="panel audit-panel" aria-labelledby="audit-heading"><div className="panel-head"><div><span className="eyebrow">审计与来源</span><h3 id="audit-heading">研究证据可追溯</h3></div><code className="mono">batch {shortId(acceptedStudy.batch_id)}</code></div><div className="audit-facts"><span><strong>{validation.pre_period_equal_pairs}/{validation.paired_comparisons}</strong> 配对在干预前 {validation.pre_period_snapshots_per_pair} 个快照完全一致</span><span><strong>{validation.snapshots_audited.toLocaleString('zh-CN')}</strong> 份快照重算通过</span><span><strong>{validation.events_audited.toLocaleString('zh-CN')}</strong> 条事件完成守恒对账</span><span><strong>{validation.simulated_hours.toLocaleString('zh-CN')}</strong> 小时已模拟</span></div><details className="source-hashes"><summary>查看归档数据指纹</summary><p>数据库 SHA-256 <code>{validation.database_sha256}</code></p>{Object.entries(validation.source_artifacts).map(([name, digest]) => <p key={name}>{name} SHA-256 <code>{digest}</code></p>)}</details></section>
    <details className="live-metrics-panel"><summary><span><span className="eyebrow">当前运行观察</span><strong>单次运行实时状态与小时趋势</strong></span><span className="mono">{metrics.length ? `T${latest?.tick}` : '暂无采样'}</span></summary>
      <section className="panel metrics-panel"><div className="panel-head"><div><span className="eyebrow">单次运行</span><h3>当前世界状态</h3></div><span className="mono muted">{metrics.length ? `T${latest?.tick}` : '暂无采样'}</span></div>
        {!metrics.length ? <EmptyState title="还没有指标样本" body="推进运行后，每小时指标会在这里形成趋势。" /> : <div className="metrics-grid">
          <MetricCard label="居民" value={String(num(latest?.population))} note="当前人口" accent="blue" />
          <MetricCard label="就业率" value={percent(latest?.employment_rate)} note="人口中的就业比例" accent="teal" />
          <MetricCard label="商店库存" value={String(Math.round(num(latest?.shop_stock)))} note={`销量 ${Math.round(num(latest?.sales_units))}`} accent="amber" />
          <MetricCard label="总现金" value={money(latest?.total_cash)} note={`通勤 ${num(latest?.commute_hours).toFixed(1)} h`} accent="violet" />
        </div>}
      </section>
      <section className="panel trends-panel"><div className="panel-head"><div><span className="eyebrow">当前运行趋势</span><h3>最近 36 个已提交小时</h3></div><span className="panel-note">非配对实验终点</span></div>{metrics.length ? <div className="trend-list">{metricRows.map(([label, key, tone]) => <div className="trend-row" key={key}><div className="trend-label"><strong>{label}</strong><span>{key === 'mean_price' ? money(latest?.[key]) : num(latest?.[key]).toFixed(1)}</span></div><MiniTrend values={values(key)} color={tone === 'amber' ? '#e4ae58' : tone === 'violet' ? '#b39ad8' : tone === 'teal' ? '#69b9a5' : '#80b7c8'} /><span className="trend-ticks"><small>T{metrics[Math.max(0, metrics.length - 36)]?.tick}</small><small>T{latest?.tick}</small></span></div>)}</div> : <EmptyState title="等待趋势样本" body="单次运行每小时指标会在这里显示。" />}</section>
    </details>
    <section className="panel experiments-panel"><div className="panel-head"><div><span className="eyebrow">本机实验工作流</span><h3>提交并跟踪新批次</h3></div><button className="button button-primary small" onClick={onCreateExperiment}><Icon name="plus" size={15} />创建实验</button></div>
      <p className="experiment-queue-intro">以下是当前本机数据库中的运行任务；上方归档研究用于查看已经完成并经过审计的正式证据。新任务仅在明确提交后启动。</p>
      {experiments.length === 0 ? <EmptyState title="还没有实验" body="选择一个干预和重复次数，提交一个配对实验批次。" /> : <div className="experiment-layout"><div className="experiment-list">{experiments.map((experiment) => <button className={`experiment-row ${experiment.id === selectedExperiment?.id ? 'selected' : ''}`} key={experiment.id} onClick={() => onSelectExperiment(experiment.id)}><div><strong>{shortId(experiment.id)}</strong><span>{experiment.treatments.map((item) => treatmentName[item] ?? item).join(' / ')}</span></div><div className="experiment-progress"><span>{experiment.completed_runs}/{experiment.total_runs}</span><StatusText status={experiment.status} /></div></button>)}</div>{selectedExperiment && <ExperimentDetail experiment={selectedExperiment} onRefresh={onRefreshExperiment} />}</div>}
    </section>
  </div>
}

function StatusText({ status }: { status: string }) {
  const map: Record<string, string> = { queued: '排队中', running: '运行中', completed: '已完成', failed: '失败' }
  return <span className={`experiment-status ${status}`}>{map[status] ?? status}</span>
}

function ExperimentDetail({ experiment, onRefresh }: { experiment: Experiment; onRefresh: (id: string) => void }) {
  const complete = experiment.status === 'completed' && experiment.completed_runs === experiment.total_runs
  return <div className="experiment-detail"><div className="detail-top"><span className="eyebrow">批次详情</span><div className="report-actions"><StatusText status={experiment.status} /><button className="button button-quiet small" disabled={!complete} onClick={() => window.location.assign(api.exportExperimentUrl(experiment.id, 'csv'))}>导出 CSV</button><button className="button button-quiet small" disabled={!complete} onClick={() => window.location.assign(api.exportExperimentUrl(experiment.id, 'json'))}>导出 JSON</button><button className="icon-button" onClick={() => onRefresh(experiment.id)} aria-label="刷新批次" title="刷新批次"><Icon name="refresh" size={15} /></button></div></div>
    <div className="detail-facts"><span><b>{experiment.replicates}</b> 对 / 干预</span><span><b>{experiment.completed_runs}/{experiment.total_runs}</b> 运行完成</span><span><b>{experiment.progress_percent ?? 0}%</b> 进度</span><span><b>{experiment.seed}</b> 起始种子</span></div>
    {experiment.error && <p className="error-inline">{experiment.error}</p>}
    {experiment.current_run && <div className="current-run-progress"><p className="small-copy mono">当前模拟：T{experiment.current_run.tick} / {experiment.current_run.max_ticks}</p><progress max={experiment.current_run.max_ticks} value={experiment.current_run.tick} aria-label={`当前模拟进度 T${experiment.current_run.tick} / ${experiment.current_run.max_ticks}`} /></div>}
    {Object.entries(experiment.summary ?? {}).map(([treatment, summary]) => <div className="pair-table" key={treatment}>
      <div className="pair-head"><span>{treatmentName[treatment]} · T{experiment.max_ticks ?? 720}</span><span>平均配对差 ± 样本 SD</span><span>重复数</span></div>
      {Object.entries(summary).map(([key, value]) => <div className="pair-row" key={key}><span>{outcomeMeta[key]?.label ?? key}<small>{outcomeMeta[key]?.unit}</small></span><span>{formatOutcome(key, value.mean, true)} ± {value.sd === null ? '不适用（1 对）' : formatOutcome(key, value.sd)}</span><span>n={experiment.replicates}</span></div>)}
    </div>)}
    <div className="pair-table seed-pair-table"><div className="pair-head"><span>干预 · seed</span><span>基线库存 → 干预库存</span><span>配对核验 / 终点差</span></div>
      {experiment.pairs?.map(pair => <div className="pair-row" key={`${pair.treatment}-${pair.seed}`}><span>{treatmentName[pair.treatment]} · {pair.seed}</span><span>{pair.baseline && pair.intervention ? `${pair.baseline.shop_stock} → ${pair.intervention.shop_stock} 件` : '尚未完成'}</span><span>{pair.pre_equal === false ? 'T0–T168 不一致' : pair.pre_equal === true ? 'T0–T168 一致' : '核验中'}{pair.delta ? ` · 库存 ${formatOutcome('shop_stock', pair.delta.shop_stock, true)} · 饥饿 ${formatOutcome('mean_hunger', pair.delta.mean_hunger, true)}` : ''}</span></div>)}
    </div><p className="disclaimer">{experiment.disclaimer}</p></div>
}

function RunControls({ run, reviewTick, targetTick, onReviewTick, onAdvance, onCommand, busy }: { run?: Run; reviewTick: number; targetTick: number; onReviewTick: (tick: number) => void; onAdvance: (ticks: number) => void; onCommand: (command: 'resume' | 'pause' | 'stop') => void; busy: boolean }) {
  if (!run) return null
  const canAdvance = run.status === 'paused'
  return <div className="run-controls">
    <div className="control-left"><div className="control-title"><span className="eyebrow">时间控制</span><strong>{tickLabel(targetTick)}</strong>{targetTick !== reviewTick ? <span className="history-tag">正在读取历史快照</span> : targetTick !== run.tick && <span className="history-tag">历史回看</span>}</div><input type="range" min="0" max={run.tick} value={targetTick} onChange={(event) => onReviewTick(Number(event.target.value))} aria-label="选择回看时间" /><div className="range-labels"><span>T0</span><span>回看 T{targetTick}</span><span>当前 T{run.tick}</span></div></div>
    <div className="control-actions"><button className="button button-quiet" onClick={() => onAdvance(1)} disabled={!canAdvance || busy} title="推进一个小时"><Icon name="arrow" size={15} />+1 小时</button><button className="button button-quiet" onClick={() => onAdvance(24)} disabled={!canAdvance || busy} title="推进一天"><Icon name="clock" size={15} />+1 天</button>{run.status === 'running' ? <button className="button button-outline" onClick={() => onCommand('pause')} disabled={busy}><Icon name="pause" size={15} />暂停</button> : <button className="button button-primary" onClick={() => onCommand('resume')} disabled={busy || run.status === 'completed' || run.status === 'stopped'}><Icon name="play" size={15} />继续运行</button>}<button className="button danger-quiet" onClick={() => onCommand('stop')} disabled={busy || run.status === 'stopped' || run.status === 'completed'} aria-label="停止运行"><Icon name="stop" size={15} />停止</button></div>
  </div>
}

export function App() {
  const [mode, setMode] = useState<Mode>('field')
  const [mapView, setMapView] = useState<MapView>('scene')
  const [runs, setRuns] = useState<Run[]>([])
  const [selectedRunId, setSelectedRunId] = useState('')
  const [run, setRun] = useState<Run>()
  const [world, setWorld] = useState<WorldState | null>(null)
  const [agents, setAgents] = useState<Agent[]>([])
  const [metrics, setMetrics] = useState<Metric[]>([])
  const [experiments, setExperiments] = useState<Experiment[]>([])
  const [selectedExperimentId, setSelectedExperimentId] = useState('')
  const [selectedAgentId, setSelectedAgentId] = useState('')
  const [reviewTick, setReviewTick] = useState(0)
  const [targetTick, setTargetTick] = useState(0)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [streamStatus, setStreamStatus] = useState<'connected' | 'reconnecting'>('reconnecting')
  const [createOpen, setCreateOpen] = useState(false)
  const [experimentOpen, setExperimentOpen] = useState(false)
  const [newRun, setNewRun] = useState({ seed: 2026, treatment: 'baseline', max_ticks: 720 })
  const [experimentForm, setExperimentForm] = useState({ replicates: 10, seed: 2026, treatments: ['food_shortage'], max_ticks: 720 })
  const streamCursors = useRef(new Map<string, number>())
  const requestVersion = useRef(0)
  const pinnedTick = useRef<number>()
  const runTickRef = useRef(0)
  const reviewTickRef = useRef(0)
  const refreshTimer = useRef<number>()

  const loadRuns = useCallback(async (preferredId?: string) => {
    const response = await api.listRuns()
    const merged = [...response.items]
    setRuns((previous) => {
      const known = new Set(merged.map((item) => item.id))
      for (const item of previous) if (!known.has(item.id)) merged.push(item)
      return merged
    })
    const nextId = preferredId || selectedRunId || merged[0]?.id || ''
    if (nextId && nextId !== selectedRunId) setSelectedRunId(nextId)
    return response.items
  }, [selectedRunId])

  const loadRunData = useCallback(async (runId: string, tick?: number) => {
    const version = ++requestVersion.current
    setLoading(true)
    setError('')
    try {
      const current = await api.getRun(runId)
      const targetTick = tick === undefined ? current.tick : Math.min(tick, current.tick)
      const [state, residentData, metricData] = await Promise.all([
        api.getState(runId, targetTick),
        api.getAgents(runId, targetTick),
        api.getMetrics(runId, Math.max(-1, targetTick - 36), Math.min(36, targetTick + 1)),
      ])
      if (version !== requestVersion.current) return
      setRun(current)
      setRuns(previous => previous.map(item => item.id === current.id ? current : item))
      runTickRef.current = current.tick
      setWorld(state)
      setAgents(residentData.items)
      setMetrics(metricData.items)
      setReviewTick(targetTick)
      reviewTickRef.current = targetTick
      setTargetTick(targetTick)
      setSelectedAgentId((existing) => tick === undefined && !pinnedTick.current || residentData.items.some((agent) => agent.id === existing) ? existing : '')
    } catch (caught) {
      if (version === requestVersion.current) {
        setTargetTick(reviewTickRef.current)
        setError(caught instanceof Error ? caught.message : '读取运行数据失败')
      }
    } finally {
      if (version === requestVersion.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadRuns().catch((caught) => setError(caught instanceof Error ? caught.message : '无法连接数据服务')).finally(() => setLoading(false))
    api.listExperiments().then((response) => {
      setExperiments(response.items)
      setSelectedExperimentId((current) => current || response.items[0]?.id || '')
    }).catch(() => undefined)
    const experimentPoll = window.setInterval(() => {
      api.listExperiments().then((response) => setExperiments(response.items)).catch(() => undefined)
    }, 2500)
    return () => window.clearInterval(experimentPoll)
  }, [])

  useEffect(() => {
    if (!selectedRunId) return
    runTickRef.current = 0; reviewTickRef.current = 0; pinnedTick.current = undefined
    setRun(undefined); setWorld(null); setAgents([]); setMetrics([]); setReviewTick(0); setTargetTick(0)
    void loadRunData(selectedRunId)
    const stop = openRunStream(selectedRunId, streamCursors.current.get(selectedRunId) ?? 0, (envelope) => {
      streamCursors.current.set(selectedRunId, envelope.cursor)
      if (envelope.tick <= runTickRef.current || refreshTimer.current !== undefined) return
      refreshTimer.current = window.setTimeout(() => {
        refreshTimer.current = undefined
        void loadRunData(selectedRunId, pinnedTick.current)
      }, 280)
    }, setStreamStatus)
    return () => { stop(); window.clearTimeout(refreshTimer.current); refreshTimer.current = undefined; requestVersion.current++ }
  }, [selectedRunId, loadRunData])

  const selectedAgent = agents.find((agent) => agent.id === selectedAgentId)
  const selectedExperiment = experiments.find((experiment) => experiment.id === selectedExperimentId)

  const reviewAt = async (tick: number) => {
    if (!selectedRunId || tick === targetTick && tick === reviewTick) return
    setTargetTick(tick)
    pinnedTick.current = tick < runTickRef.current ? tick : undefined
    await loadRunData(selectedRunId, tick)
  }

  const advance = async (ticks: number) => {
    if (!selectedRunId) return
    setBusy(true); setError('')
    try {
      const next = await api.advance(selectedRunId, ticks)
      setRun(next); setRuns((previous) => previous.map((item) => item.id === next.id ? next : item))
      await loadRunData(selectedRunId, pinnedTick.current)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '推进运行失败')
    } finally { setBusy(false) }
  }

  const command = async (name: 'resume' | 'pause' | 'stop') => {
    if (!selectedRunId) return
    setBusy(true); setError('')
    try {
      const next = await api.command(selectedRunId, name)
      setRun(next); setRuns((previous) => previous.map((item) => item.id === next.id ? next : item))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '运行控制失败')
    } finally { setBusy(false) }
  }

  const createRun = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setError('')
    try {
      const created = await api.createRun({ seed: newRun.seed, treatment: newRun.treatment, max_ticks: newRun.max_ticks, scenario_id: 'harbor_town_v001' })
      setCreateOpen(false); setRuns((previous) => [created, ...previous]); setSelectedRunId(created.id)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '创建运行失败') } finally { setBusy(false) }
  }

  const createExperiment = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setError('')
    try {
      const created = await api.createExperiment({ replicates: experimentForm.replicates, seed: experimentForm.seed, treatments: experimentForm.treatments, max_ticks: experimentForm.max_ticks })
      setExperiments((previous) => [created, ...previous]); setSelectedExperimentId(created.id); setExperimentOpen(false)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '创建实验失败') } finally { setBusy(false) }
  }

  const refreshExperiment = async (id: string) => {
    try {
      const result = await api.getExperiment(id)
      setExperiments((previous) => previous.map((item) => item.id === id ? result : item))
      setSelectedExperimentId(id)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '刷新批次失败')
    }
  }

  return <div className="app-shell">
    <RunPicker runs={runs} selectedId={selectedRunId} onSelect={setSelectedRunId} onCreate={() => setCreateOpen(true)} />
    <main className="workspace">
      <header className="topbar"><div className="brand-mobile"><span className="brand-mark">AT</span><span>Project ATLAS</span></div><div className="view-switcher" role="tablist" aria-label="观察模式"><button className={mode === 'field' ? 'active' : ''} onClick={() => setMode('field')} role="tab" aria-selected={mode === 'field'}><Icon name="map" size={16} />现场</button><button className={mode === 'research' ? 'active' : ''} onClick={() => setMode('research')} role="tab" aria-selected={mode === 'research'}><Icon name="chart" size={16} />研究</button></div><div className="topbar-right"><span className={`stream-state ${streamStatus}`}><i />{streamStatus === 'connected' ? '实时同步' : '正在重连'}</span><button className="icon-button" onClick={() => selectedRunId && loadRunData(selectedRunId, reviewTick)} aria-label="刷新数据"><Icon name="refresh" size={17} /></button><span className="top-date">云港镇 · 合成社会模拟</span></div></header>
      <div className="content-scroll">
        <div className="page-heading"><div><span className="eyebrow">PROJECT ATLAS / {mode === 'field' ? 'FIELD NOTES' : 'RESEARCH LEDGER'}</span><h1>{mode === 'field' ? '现场观测' : '研究台账'}</h1><p>{run ? <><span className="run-code">RUN {shortId(run.id)}</span> · {treatmentName[run.treatment] ?? run.treatment} · 合成情景：云港镇</> : '从一个暂停的运行开始你的观察。'}</p></div>{run && <div className="heading-meta"><StatusPill status={run.status} /><span className="tick-badge"><Icon name="clock" size={14} /> T{run.tick} / {run.max_ticks}</span></div>}</div>
        {error && <div className="error-banner" role="alert"><Icon name="signal" size={16} /><span>{error}</span><button onClick={() => setError('')} aria-label="关闭提示"><Icon name="close" size={15} /></button></div>}
        {!selectedRunId && !loading ? <div className="full-empty"><EmptyState title="选择一个运行开始观察" body="左侧会列出本地数据库中的所有运行。你可以创建一个新的基线或干预运行。" action={<button className="button button-primary" onClick={() => setCreateOpen(true)}><Icon name="plus" size={16} />新建运行</button>} /></div> : loading && !run ? <div className="full-empty"><div className="loading-spinner" /><span>正在读取港湾数据…</span></div> : <>{mode === 'field' ? <FieldView world={world} agents={agents} runId={selectedRunId} reviewTick={reviewTick} selectedAgent={selectedAgent} selectedAgentId={selectedAgentId} mapView={mapView} onMapViewChange={setMapView} onSelectAgent={setSelectedAgentId} onCloseAgent={() => setSelectedAgentId('')} onReview={reviewAt} /> : <ResearchView metrics={metrics} experiments={experiments} selectedExperiment={selectedExperiment} onSelectExperiment={setSelectedExperimentId} onCreateExperiment={() => setExperimentOpen(true)} onRefreshExperiment={refreshExperiment} />}<RunControls run={run} reviewTick={reviewTick} targetTick={targetTick} onReviewTick={reviewAt} onAdvance={advance} onCommand={command} busy={busy} /></>}
      </div>
    </main>
    {createOpen && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && setCreateOpen(false)}><form className="modal" onSubmit={createRun}><div className="modal-head"><div><span className="eyebrow">新建观测</span><h2>创建一个运行</h2></div><button type="button" className="icon-button" onClick={() => setCreateOpen(false)} aria-label="关闭"><Icon name="close" /></button></div><p className="modal-copy">运行创建后会保持暂停。你可以按小时或按天推进，并在两个视图中同步观察同一时刻。</p><label>干预方案<select value={newRun.treatment} onChange={(event) => setNewRun({ ...newRun, treatment: event.target.value })}><option value="baseline">基线</option><option value="food_shortage">食物短缺</option><option value="road_closure">道路封闭</option><option value="new_shop">新商店</option></select></label><div className="form-grid"><label>随机种子<input type="number" value={newRun.seed} onChange={(event) => setNewRun({ ...newRun, seed: Number(event.target.value) })} /></label><label>最大小时<input type="number" min="1" max="720" value={newRun.max_ticks} onChange={(event) => setNewRun({ ...newRun, max_ticks: Number(event.target.value) })} /></label></div><div className="modal-actions"><button type="button" className="button button-quiet" onClick={() => setCreateOpen(false)}>取消</button><button className="button button-primary" disabled={busy} type="submit"><Icon name="plus" size={16} />创建运行</button></div></form></div>}
    {experimentOpen && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && setExperimentOpen(false)}><form className="modal" onSubmit={createExperiment}><div className="modal-head"><div><span className="eyebrow">研究台账</span><h2>配置配对实验</h2></div><button type="button" className="icon-button" onClick={() => setExperimentOpen(false)} aria-label="关闭"><Icon name="close" /></button></div><p className="modal-copy">每个情景都与同 seed 基线成对比较，在第 8–14 天施加干预并追踪到第 30 天。任务会持久保存，可重启后恢复。</p><fieldset className="treatment-options"><legend>对照基线的干预情景</legend>{Object.entries(acceptedStudy.treatments).map(([id, treatment]) => { const checked = experimentForm.treatments.includes(id); return <label className="treatment-option" key={id}><input type="checkbox" checked={checked} onChange={() => setExperimentForm({ ...experimentForm, treatments: checked ? experimentForm.treatments.filter((item) => item !== id) : [...experimentForm.treatments, id] })} /><span><strong>{treatment.label}</strong><small>{treatment.description}</small></span></label> })}</fieldset><label>单次模拟小时<input type="number" min="720" max="720" step="24" readOnly value={experimentForm.max_ticks} /></label><div className="form-grid"><label>seed 对数 <span className="field-hint">1–20 · 默认 10</span><input type="number" min="1" max="20" value={experimentForm.replicates} onChange={(event) => setExperimentForm({ ...experimentForm, replicates: Math.max(1, Math.min(20, Number(event.target.value))) })} /></label><label>起始 seed<input type="number" min="0" value={experimentForm.seed} onChange={(event) => setExperimentForm({ ...experimentForm, seed: Math.max(0, Number(event.target.value)) })} /></label></div><p className="experiment-workload" aria-live="polite">设计：{experimentForm.treatments.length} 个干预 × {experimentForm.replicates} 对 × 2 组 = <strong>{2 * experimentForm.replicates * experimentForm.treatments.length} 次运行</strong> · seeds {experimentForm.seed}–{experimentForm.seed + experimentForm.replicates - 1} · T720 读取终点</p><div className="modal-actions"><button type="button" className="button button-quiet" onClick={() => setExperimentOpen(false)}>取消</button><button className="button button-primary" disabled={busy || experimentForm.treatments.length === 0} type="submit"><Icon name="flask" size={16} />提交 {2 * experimentForm.replicates * experimentForm.treatments.length} 次运行</button></div></form></div>}
  </div>
}
