import { test, expect } from '@playwright/test'

test.describe('Harbor Town console', () => {
  test('desktop runs one real tick, switches live views, and reviews experiment outputs', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByRole('heading', { name: '现场观测' })).toBeVisible()

    await page.getByRole('button', { name: '新建运行' }).first().click()
    await expect(page.getByRole('heading', { name: '创建一个运行' })).toBeVisible()
    await page.getByLabel('随机种子').fill('2026')
    await page.getByLabel('最大小时').fill('48')
    await page.getByRole('button', { name: '创建运行' }).click()

    await expect(page.locator('.run-row.selected')).toBeVisible()
    const advanceHour = page.getByRole('button', { name: /\+1 小时/ })
    await expect(advanceHour).toBeEnabled({ timeout: 20_000 })
    await advanceHour.click()
    await expect(page.getByText(/T1 \/ 48/)).toBeVisible()

    await page.getByRole('tab', { name: '研究' }).click()
    await expect(page.getByRole('heading', { name: '研究台账' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '短期干预对供应与交易的影响' })).toBeVisible()
    await page.getByText('当前运行观察单次运行实时状态与小时趋势T1').click()
    await expect(page.getByText('当前世界状态')).toBeVisible()
    await expect(page.getByText('T1 / 48')).toBeVisible()
    await page.getByRole('button', { name: '创建实验' }).click()
    await expect(page.getByRole('heading', { name: '配置配对实验' })).toBeVisible()
    await page.getByLabel('seed 对数').fill('1')
    await expect(page.locator('.experiment-workload')).toContainText('2 次运行')
    await page.getByRole('checkbox', { name: /港区道路封闭/ }).check()
    await page.getByRole('checkbox', { name: /新商店进入/ }).check()
    await expect(page.locator('.experiment-workload')).toContainText('6 次运行')
  })

  test('research view explains the accepted paired study and exposes auditable outcomes', async ({ page }) => {
    await page.request.post('/api/v1/runs', { data: { seed: 2026, max_ticks: 1 } })
    await page.goto('/')
    await page.getByRole('tab', { name: '研究' }).click()
    await expect(page.getByRole('heading', { name: '短期干预对供应与交易的影响' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '干预组减基线组 · T720' })).toBeVisible()
    await expect(page.getByRole('table', { name: /每个处理组包含 10 个同 seed 配对/ })).toBeVisible()
    await expect(page.getByRole('row', { name: /商店库存.*-49\.6.*\+80\.5/ })).toBeVisible()
    await expect(page.getByText('终点归零只说明该时点的指标差为零')).toBeVisible()
    await expect(page.getByText(/30\/30.*169 个快照完全一致/)).toBeVisible()
    await expect(page.getByRole('link', { name: '下载研究数据' })).toHaveAttribute('href', '/research/accepted-study.json')
    const download = await page.request.get('/research/accepted-study.json')
    expect(download.ok()).toBeTruthy()
    expect((await download.json()).audit.completed_runs).toBe(60)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)
  })

  test('completed one-pair batch downloads paired CSV evidence', async ({ page, request }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop', 'one full-horizon experiment is exercised once in desktop Chrome')
    test.setTimeout(90_000)
    await request.post('/api/v1/runs', { data: { seed: 51, max_ticks: 1 } })
    await page.goto('/')
    await page.getByRole('tab', { name: '研究' }).click()
    await page.getByRole('button', { name: '创建实验' }).click()
    await page.getByLabel('seed 对数').fill('1')
    await page.getByRole('button', { name: /提交 2 次运行/ }).click()
    const list = await request.get('/api/v1/experiments')
    const first = (await list.json()).items[0]
    await expect(page.getByRole('button', { name: '导出 CSV' })).toBeDisabled()
    await expect(page.getByRole('button', { name: '导出 JSON' })).toBeDisabled()
    const premature = await request.get(`/api/v1/experiments/${first.id}/export?format=csv`)
    expect(premature.status()).toBe(409)
    await expect.poll(async () => (await request.get(`/api/v1/experiments/${first.id}`)).json(), { timeout: 30_000 })
      .toMatchObject({ status: 'completed', completed_runs: 2 })
    await page.reload()
    await page.getByRole('tab', { name: '研究' }).click()
    await expect(page.getByRole('button', { name: '刷新批次' })).toBeVisible()
    await page.getByRole('button', { name: '刷新批次' }).click()
    await expect(page.getByRole('button', { name: '导出 CSV' })).toBeEnabled()
    const csv = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 CSV' }).click()
    const csvDownload = await csv
    expect(csvDownload.suggestedFilename()).toBe(`${first.id}.csv`)
    const json = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 JSON' }).click()
    const jsonDownload = await json
    expect(jsonDownload.suggestedFilename()).toBe(`${first.id}.json`)
  })

  test('review clock controls the 36 hourly samples and newest event pages', async ({ page, request }) => {
    const created = await request.post('/api/v1/runs', { data: { seed: 67, max_ticks: 72 } })
    const { id } = await created.json()
    expect((await request.post(`/api/v1/runs/${id}/advance`, { data: { ticks: 60 } })).ok()).toBeTruthy()
    const newest = await (await request.get(`/api/v1/runs/${id}/events?order=desc&through_tick=60&limit=250`)).json()
    await page.goto('/')
    await expect(page.locator('.tick-badge')).toContainText('T60 / 72')
    await expect(page.locator('.timeline-item')).toHaveCount(250)
    await expect(page.locator('.timeline-item').first()).toHaveAttribute('data-cursor', String(newest.items[0].cursor))
    await expect(page.locator('.timeline-entry').first().locator('.timeline-source')).toContainText(newest.items[0].summary)
    await page.getByRole('button', { name: '更早事件' }).click()
    await expect(page.locator('.timeline-item').first()).toHaveAttribute('data-cursor', String(newest.items.at(-1).cursor - 1))
    await page.getByRole('button', { name: '较新事件' }).click()
    await expect(page.locator('.timeline-item').first()).toHaveAttribute('data-cursor', String(newest.items[0].cursor))
    await page.getByRole('tab', { name: '研究' }).click()
    const slider = page.getByRole('slider', { name: '选择回看时间' })
    await slider.focus()
    await slider.press('ArrowLeft')
    await expect(slider).toHaveValue('59')
    await slider.fill('40')
    await expect(page.locator('.metrics-panel .mono')).toHaveText('T40')
    await expect(page.locator('.trend-ticks').first()).toHaveText('T5T40')
    await expect(page.locator('.trend-row polyline').first()).toHaveJSProperty('tagName', 'polyline')
    expect((await page.locator('.trend-row polyline').first().getAttribute('points'))?.split(' ')).toHaveLength(36)
    expect((await request.post(`/api/v1/runs/${id}/advance`, { data: { ticks: 1 } })).ok()).toBeTruthy()
    await expect(page.locator('.tick-badge')).toContainText('T61 / 72')
    await expect(page.locator('.metrics-panel .mono')).toHaveText('T40')
    await expect(page.getByRole('alert')).toHaveCount(0)
  })

  test('scene view follows projected locations and keeps history on one model snapshot', async ({ page, request }) => {
    const created = await request.post('/api/v1/runs', { data: { seed: 2026, max_ticks: 48 } })
    const { id } = await created.json()
    expect((await request.post(`/api/v1/runs/${id}/advance`, { data: { ticks: 10 } })).ok()).toBeTruthy()
    const [stateResponse, agentsResponse] = await Promise.all([
      request.get(`/api/v1/runs/${id}/state?tick=10`),
      request.get(`/api/v1/runs/${id}/agents?tick=10`),
    ])
    const eventResponse = await request.get(`/api/v1/runs/${id}/events?order=asc&limit=250`)
    const world = await stateResponse.json()
    const agents = (await agentsResponse.json()).items
    const events = (await eventResponse.json()).items
    const historicalEvent = events.find((event: { tick: number }) => event.tick < 10)
    expect(historicalEvent).toBeTruthy()
    const northernResidents = agents.filter((agent: { location: string }) => agent.location === 'north_homes')
    await page.goto('/')
    await expect(page.getByRole('heading', { name: '云港镇 · 第 1 天' })).toBeVisible()
    await expect(page.locator('.district-summary')).toContainText(`生活区 ${agents.filter((agent: { location: string }) => world.locations.find((location: { id: string; district: string }) => location.id === agent.location)?.district === 'residential').length} 位`)
    await expect(page.locator('.map-node')).toHaveCount(world.locations.length)
    const projected = await page.evaluate(() => {
      const canvas = document.querySelector('.map-canvas')!.getBoundingClientRect()
      const markers = Array.from(document.querySelectorAll<HTMLElement>('.map-location'))
      return Object.fromEntries(markers.map((marker) => [marker.querySelector('.map-node')!.getAttribute('title')!.split(' · ')[0], {
        x: ((marker.getBoundingClientRect().left + marker.getBoundingClientRect().width / 2 - canvas.left) / canvas.width) * 100,
        y: ((marker.getBoundingClientRect().top + marker.getBoundingClientRect().height / 2 - canvas.top) / canvas.height) * 100,
      }]))
    })
    expect(projected['老码头'].x).toBeLessThan(25)
    expect(projected['老码头'].y).toBeLessThan(30)
    await expect(page.getByRole('button', { name: '路网' })).toHaveAttribute('aria-pressed', 'false')
    await page.getByRole('button', { name: '路网' }).click()
    await expect(page.locator('.map-canvas')).toHaveClass(/network-view/)
    await expect(page.getByRole('button', { name: '路网' })).toHaveAttribute('aria-pressed', 'true')

    const northernLocation = page.getByRole('button', { name: `北岸住区，${northernResidents.length} 位居民，1 家商店` })
    await northernLocation.click()
    const expectedResident = northernResidents.find((agent: { activity: string }) => agent.activity === 'working') ?? northernResidents[0]
    const residentName = `镇民 ${expectedResident.name.match(/\d+/)?.[0]}`
    await page.locator('.location-people').getByRole('button', { name: new RegExp(residentName) }).click()
    await expect(page.locator('.scene-selection')).toContainText(residentName)
    await expect(page.locator('.resident-panel')).toContainText(residentName)
    await expect(page.locator('.resident-panel')).toContainText('北岸住区')
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)

    const slider = page.getByRole('slider', { name: '选择回看时间' })
    await expect(slider).toHaveValue('10')
    await page.getByRole('button', { name: '新建运行' }).first().click()
    await expect(page.getByRole('heading', { name: '创建一个运行' })).toBeVisible()
    await page.getByLabel('干预方案').selectOption('new_shop')
    await page.getByLabel('随机种子').fill('2026')
    await page.getByLabel('最大小时').fill('720')
    await page.getByRole('button', { name: '创建运行' }).click()
    const runLabel = page.locator('.run-row.selected .run-label')
    await expect(page.locator('.run-row.selected .run-treatment')).toHaveText('新商店')
    const runIdPrefix = (await runLabel.textContent())!.replace(/^RUN /, '')
    const interventionRun = (await (await request.get('/api/v1/runs')).json()).items.find((run: { id: string }) => run.id.startsWith(runIdPrefix))
    expect(interventionRun).toBeTruthy()
    expect((await request.post(`/api/v1/runs/${interventionRun.id}/advance`, { data: { ticks: 169 } })).ok()).toBeTruthy()
    await page.reload()
    const interventionRow = page.locator('.run-row').filter({ hasText: `RUN ${runIdPrefix}` })
    await expect(interventionRow).toBeVisible()
    await interventionRow.click()
    await expect(page.locator('.tick-badge')).toContainText('T169 / 720')
    const interventionSlider = page.getByRole('slider', { name: '选择回看时间' })
    await expect(interventionSlider).toHaveValue('169')
    const futureState = await request.get(`/api/v1/runs/${interventionRun.id}/state?tick=169`)
    expect(futureState.ok()).toBeTruthy()
    expect((await futureState.json()).businesses).toHaveLength(10)
    const [stateBeforeShop, agentsBeforeShop] = await Promise.all([
      request.get(`/api/v1/runs/${interventionRun.id}/state?tick=168`),
      request.get(`/api/v1/runs/${interventionRun.id}/agents?tick=168`),
    ])
    const beforeShopWorld = await stateBeforeShop.json()
    const beforeShopAgents = (await agentsBeforeShop.json()).items
    const [stateAfterShop, agentsAfterShop] = await Promise.all([
      request.get(`/api/v1/runs/${interventionRun.id}/state?tick=169`),
      request.get(`/api/v1/runs/${interventionRun.id}/agents?tick=169`),
    ])
    const afterShopWorld = await stateAfterShop.json()
    const afterShopAgents = (await agentsAfterShop.json()).items
    expect(beforeShopWorld.businesses).toHaveLength(9)
    expect(afterShopWorld.businesses).toHaveLength(10)
    expect(beforeShopAgents).toHaveLength(50)
    expect(afterShopAgents).toHaveLength(50)
    expect(beforeShopWorld.roads.map((road: { id: string; open: boolean }) => [road.id, road.open])).toEqual(afterShopWorld.roads.map((road: { id: string; open: boolean }) => [road.id, road.open]))
    const openingEvents = (await (await request.get(`/api/v1/runs/${interventionRun.id}/events?through_tick=169&order=desc&limit=250`)).json()).items
    const openingEvent = openingEvents.find((event: { kind: string }) => event.kind === 'business_opened')
    expect(openingEvent).toMatchObject({ tick: 169, actor: 'business_010', summary: 'Tideway Foods opens.', location: 'south_market' })
    const residentsBeforeOpen = beforeShopAgents.filter((agent: { location: string }) => agent.location === 'south_market')
    const residentsAfterOpen = afterShopAgents.filter((agent: { location: string }) => agent.location === 'south_market')
    const previousShopCount = beforeShopWorld.businesses.filter((business: { location: string }) => business.location === 'south_market').length
    const currentShopCount = afterShopWorld.businesses.filter((business: { location: string }) => business.location === 'south_market').length
    const control = interventionSlider
    const southMarketTrigger = page.locator('.map-node[aria-label*="南集市"]')
    await southMarketTrigger.scrollIntoViewIfNeeded()
    await southMarketTrigger.click()
    await expect(page.locator('.location-people')).toBeVisible()
    const residentId = await page.locator('.location-people [data-resident]').first().getAttribute('data-resident')
    expect(residentId).toBeTruthy()
    await page.locator('.location-people [data-resident]').first().click()
    const residentHistory = page.locator('.resident-history')
    await expect(residentHistory).toHaveAttribute('data-tick', '169')
    let releaseDelayedSnapshot!: () => void
    let releaseDelayedMetrics!: () => void
    let markDelayedRequestStarted!: () => void
    let markDelayedMetricsStarted!: () => void
    const delayedSnapshot = new Promise<void>((resolve) => { releaseDelayedSnapshot = resolve })
    const delayedMetrics = new Promise<void>((resolve) => { releaseDelayedMetrics = resolve })
    const delayedRequestStarted = new Promise<void>((resolve) => { markDelayedRequestStarted = resolve })
    const delayedMetricsStarted = new Promise<void>((resolve) => { markDelayedMetricsStarted = resolve })
    await page.route(`**/api/v1/runs/${interventionRun.id}/state?tick=168`, async (route) => {
      markDelayedRequestStarted()
      await delayedSnapshot
      await route.continue()
    })
    await page.route(`**/api/v1/runs/${interventionRun.id}/metrics?*`, async (route) => {
      if (new URL(route.request().url()).searchParams.get('after') !== '132') return route.continue()
      markDelayedMetricsStarted()
      await delayedMetrics
      await route.continue()
    })
    const delayedStateResponse = page.waitForResponse((response) => {
      const url = new URL(response.url())
      return url.pathname === `/api/v1/runs/${interventionRun.id}/state` && url.searchParams.get('tick') === '168'
    })
    const delayedAgentsResponse = page.waitForResponse((response) => {
      const url = new URL(response.url())
      return url.pathname === `/api/v1/runs/${interventionRun.id}/agents` && url.searchParams.get('tick') === '168'
    })
    const delayedMetricsResponse = page.waitForResponse((response) => {
      const url = new URL(response.url())
      return url.pathname === `/api/v1/runs/${interventionRun.id}/metrics` && url.searchParams.get('after') === '132'
    })
    await control.fill('168')
    await expect(control).toHaveValue('168')
    await delayedRequestStarted
    await delayedMetricsStarted
    await control.fill('169')
    await expect(control).toHaveValue('169')
    await expect(page.locator('.scene-panel-head')).toContainText('T169')
    expect(await page.locator('.district-summary').textContent()).toContain(`${afterShopWorld.businesses.length} 家`)
    await expect(page.locator('.run-controls .history-tag')).toHaveCount(0)
    releaseDelayedSnapshot()
    const staleSnapshotResponse = await delayedStateResponse
    await staleSnapshotResponse.finished()
    expect(await staleSnapshotResponse.json()).toMatchObject({ tick: 168 })
    const staleAgentsResponse = await delayedAgentsResponse
    await staleAgentsResponse.finished()
    expect((await staleAgentsResponse.json()).items).toHaveLength(50)
    releaseDelayedMetrics()
    const staleMetricsResponse = await delayedMetricsResponse
    await staleMetricsResponse.finished()
    expect((await staleMetricsResponse.json()).items.at(-1)).toMatchObject({ tick: 168 })
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
    await page.unroute(`**/api/v1/runs/${interventionRun.id}/state?tick=168`)
    await page.unroute(`**/api/v1/runs/${interventionRun.id}/metrics?*`)
    await expect(control).toHaveValue('169')
    await expect(page.locator('.scene-panel-head')).toContainText('T169')
    await expect(residentHistory).toHaveAttribute('data-tick', '169')

    await control.fill('168')
    await expect(control).toHaveValue('168')
    await expect(page.locator('.scene-panel-head')).toContainText('T168')
    await expect(residentHistory).toHaveAttribute('data-tick', '168')
    await expect(residentHistory.locator('.resident-panel')).toContainText((beforeShopAgents.find((agent: { id: string }) => agent.id === residentId) as { name: string }).name.replace('Resident ', '镇民 '))
    await expect(page.locator('.district-summary')).toContainText(`市场区 ${beforeShopAgents.filter((agent: { location: string }) => beforeShopWorld.locations.find((location: { id: string; district: string }) => location.id === agent.location)?.district === 'market').length} 位`)
    await expect(page.locator('.map-node[aria-label*="南集市"]')).toHaveAttribute('aria-label', new RegExp(`${residentsBeforeOpen.length} 位居民，${previousShopCount} 家商店`))
    const expectedLocationCounts = new Map<string, number>()
    for (const agent of beforeShopAgents as Array<{ location: string }>) expectedLocationCounts.set(agent.location, (expectedLocationCounts.get(agent.location) ?? 0) + 1)
    for (const location of beforeShopWorld.locations as Array<{ id: string }>) {
      const count = expectedLocationCounts.get(location.id) ?? 0
      await expect(page.locator(`.map-location[data-location="${location.id}"] .map-node`)).toHaveAttribute('aria-label', new RegExp(`${count} 位居民，${beforeShopWorld.businesses.filter((business: { location: string }) => business.location === location.id).length} 家商店`))
    }
    await expect(page.locator('.district-summary')).toContainText(`通行道路 ${beforeShopWorld.roads.filter((road: { open: boolean }) => road.open).length}/${beforeShopWorld.roads.length}`)
    await expect(page.locator('.district-summary')).toContainText(`营业商店 ${beforeShopWorld.businesses.length} 家`)
    expect(await page.locator('.location-people').count()).toBe(0)
    await control.fill('169')
    await expect(control).toHaveValue('169')
    await expect(page.locator('.scene-panel-head')).toContainText('T169')
    await expect(residentHistory).toHaveAttribute('data-tick', '169')
    await expect(residentHistory.locator('.resident-panel')).toContainText((afterShopAgents.find((agent: { id: string }) => agent.id === residentId) as { name: string }).name.replace('Resident ', '镇民 '))
    await expect(page.locator('.map-node[aria-label*="南集市"]')).toHaveAttribute('aria-label', new RegExp(`${residentsAfterOpen.length} 位居民，${currentShopCount} 家商店`))
    await southMarketTrigger.scrollIntoViewIfNeeded()
    await southMarketTrigger.click()
    await expect(page.locator('.location-people')).toBeVisible()
    await expect(page.locator('.location-people')).toContainText('Tideway Foods')
    expect(await page.locator('.location-people').evaluate((panel) => {
      const rect = panel.getBoundingClientRect()
      return rect.bottom <= innerHeight && rect.right <= innerWidth && rect.left >= 0
    })).toBeTruthy()
    const dockTrigger = page.locator('.map-node[aria-label*="老码头"]')
    await dockTrigger.scrollIntoViewIfNeeded()
    await dockTrigger.click()
    await expect(page.locator('.location-people')).toContainText('Anchor Cafe')
    expect(await page.locator('.location-people').evaluate((panel) => {
      const rect = panel.getBoundingClientRect()
      return rect.bottom <= innerHeight && rect.right <= innerWidth && rect.left >= 0
    })).toBeTruthy()
    await page.locator('.location-people').press('Escape')
    await expect(page.locator('.location-people')).toHaveCount(0)
    await expect(page.locator('.timeline-item').filter({ hasText: 'Tideway Foods在南集市开门营业' })).toBeVisible()
    await expect(page.locator(`.timeline-item[data-cursor="${openingEvent.cursor}"]`)).toContainText('Tideway Foods在南集市开门营业')
    await page.locator(`.timeline-item[data-cursor="${openingEvent.cursor}"]`).click()
    await expect(control).toHaveValue('169')
    await expect(page.locator('.scene-panel-head')).toContainText('T169')
    await expect(page.locator('.district-summary')).toContainText(`${afterShopWorld.businesses.length} 家`)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)
    const firstStory = page.locator(`.timeline-item[data-cursor="${historicalEvent.cursor}"]`)
    if (await firstStory.count() === 0) {
      const currentPageOldest = Number(await page.locator('.timeline-item').last().getAttribute('data-cursor'))
      const firstEvent = (await (await request.get(`/api/v1/runs/${interventionRun.id}/events?through_tick=169&before=${currentPageOldest}&order=desc&limit=250`)).json()).items[0]
      expect(firstEvent).toBeTruthy()
      const previousStory = page.locator(`.timeline-item[data-cursor="${firstEvent.cursor}"]`)
      await page.getByRole('button', { name: '更早事件' }).click()
      await expect(previousStory).toBeVisible()
      const earlierSource = previousStory.locator('xpath=..').locator('.timeline-source')
      await earlierSource.locator('summary').click()
      await expect(earlierSource).toContainText(firstEvent.kind)
      const earlierSummary = await earlierSource.locator('p').last().textContent()
      await previousStory.click()
      await expect(slider).toHaveValue(String(firstEvent.tick))
      await expect(page.getByText('历史回看')).toBeVisible()
      await expect(page.locator('.scene-panel-head')).toContainText(`${String(firstEvent.tick % 24).padStart(2, '0')}:00`)
      await expect(page.getByRole('alert')).toHaveCount(0)
      expect(earlierSummary).toBe(firstEvent.summary)
    } else {
      await expect(firstStory).toBeVisible()
      const source = firstStory.locator('xpath=..').locator('.timeline-source')
      await source.locator('summary').click()
      await expect(source).toHaveAttribute('open', '')
      await expect(source).toContainText(historicalEvent.kind)
      const eventText = await source.locator('p').last().textContent()
      await firstStory.click()
      await expect(slider).toHaveValue(String(historicalEvent.tick))
      await expect(page.getByText('历史回看')).toBeVisible()
      await expect(page.locator('.scene-panel-head')).toContainText(`${String(historicalEvent.tick % 24).padStart(2, '0')}:00`)
      await expect(page.getByRole('alert')).toHaveCount(0)
      expect(eventText).toBe(historicalEvent.summary)
    }
  })

  test('configured viewport stays usable without horizontal overflow', async ({ page }, testInfo) => {
    await page.goto('/')
    await expect(page.getByRole('tab', { name: '现场' })).toBeVisible()
    await expect(page.getByRole('tab', { name: '研究' })).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    if (testInfo.project.name === 'mobile') expect(page.viewportSize()?.width).toBe(390)
    expect(overflow).toBeLessThanOrEqual(1)
  })
})
