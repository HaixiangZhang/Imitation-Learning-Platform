import { expect, test, type Page } from '@playwright/test'

const jobs = ['older', 'latest'].map((id) => ({
  id, action: 'train', policy: 'bc', status: 'completed', created: 1, command: [], output: id,
}))

async function mockStudio(page: Page) {
  const calls: string[] = []
  await page.route('**/api/**', (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    calls.push(path + url.search)
    const data: Record<string, unknown> = {
      '/api/health': { ok: true },
      '/api/version': {},
      '/api/policies': ['bc'],
      '/api/config': {},
      '/api/artifacts': { dataset: {}, weights: {}, jobs: {}, configs: {} },
      '/api/jobs': url.search ? { items: jobs, total: 2, limit: 20, offset: 0 } : jobs,
      '/api/detail': {
        job: jobs.find((job) => job.id === url.searchParams.get('id')),
        log: '任务已完成', log_size: 15, metrics: [], artifacts: [],
      },
    }
    return route.fulfill({ json: data[path] ?? { available: false } })
  })
  return calls
}

test('completed jobs stop refreshing, and a hidden tab pauses its list', async ({ page }) => {
  const calls = await mockStudio(page)
  await page.clock.install()
  await page.goto('/jobs?id=latest')
  await expect(page.locator('.detail-meta')).toContainText('latest')
  await expect.poll(() => calls.includes('/api/jobs/latest/result')).toBe(true)
  await page.clock.fastForward(6000)
  const lists = () => calls.filter((path) => path.startsWith('/api/jobs?')).length
  await expect.poll(lists).toBe(2)
  expect(calls.filter((path) => path.startsWith('/api/detail'))).toHaveLength(1)
  expect(calls.filter((path) => path.endsWith('/result'))).toHaveLength(1)
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.clock.fastForward(11000)
  await page.evaluate(() => {
    Reflect.deleteProperty(document, 'hidden')
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect.poll(lists).toBe(3)
})

test('late detail from a previous selection cannot replace the current job', async ({ page }) => {
  await mockStudio(page)
  let release!: () => void
  const blocked = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/api/detail?id=older', async (route) => {
    await blocked
    await route.fallback()
  })
  const pending = page.waitForRequest('**/api/detail?id=older')
  await page.goto('/jobs?id=older')
  await pending
  await page.getByRole('button', { name: /latest/ }).click()
  await expect(page.locator('.detail-meta')).toContainText('latest')
  const finished = page.waitForEvent('requestfinished', (request) => request.url().endsWith('id=older'))
  release()
  await finished
  await expect(page.locator('.detail-meta')).toContainText('latest')
})

test('a running job uses one SSE connection and refreshes its result on end', async ({ page }) => {
  const calls = await mockStudio(page)
  let snapshots = 0
  let connections = 0
  await page.route('**/api/detail?id=latest', (route) => {
    snapshots += 1
    return route.fulfill({ json: {
      job: { ...jobs[1], status: snapshots === 1 ? 'running' : 'completed' },
      log: snapshots === 1 ? '开始' : '日志收尾完成',
      log_size: 70000, metrics: [], artifacts: [],
    } })
  })
  await page.route('**/api/jobs/latest/logs?offset=70000', (route) => {
    connections += 1
    return route.fulfill({
      contentType: 'text/event-stream',
      body: 'data: {"chunk":"训练中"}\n\nevent: end\ndata: {"status":"completed"}\n\n',
    })
  })
  await page.goto('/jobs?id=latest')
  await expect(page.getByText('日志收尾完成')).toBeVisible()
  await expect.poll(() => calls.filter((path) => path.endsWith('/result')).length).toBe(1)
  expect(connections).toBe(1)
  expect(snapshots).toBe(2)
})

test('setup diagnoses hardware separately and defaults to a dry run', async ({ page }) => {
  await mockStudio(page)
  await page.route('**/api/teleop/status', route => route.fulfill({ json: { active: false, step: 0.02 } }))
  await page.route('**/api/teleop/check?mode=leader', route =>
    route.fulfill({ json: { ok: false, checks: [
      { ok: true, message: '从臂全部关节有反馈' }, { ok: false, message: '主臂缺少有效位置反馈' },
    ] } }))
  await page.goto('/setup')
  await page.getByRole('button', { name: '只读检查连接' }).click()
  await expect(page.locator('.teleop-panel')).toContainText('主臂缺少有效位置反馈')
  await page.getByLabel('我已确认现场安全、急停可用').check()
  const start = page.waitForRequest('**/api/teleop/start')
  await page.getByRole('button', { name: '开始（演练）' }).click()
  expect((await start).postDataJSON()).toEqual({ mode: 'leader', execute: false, confirm: true })
})

test('remote motion requires both confirmations and uses dedicated fields', async ({ page }) => {
  await mockStudio(page)
  await page.goto('/inference')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByPlaceholder('http://192.168.1.20:9000/predict').fill('http://fake/predict')
  await page.locator('input[type=password]').fill('test-only')
  await page.getByLabel('真机推理（把动作下发给从臂）').check()
  await expect(page.getByRole('button', { name: /开始远程推理/ })).toBeDisabled()
  await page.getByLabel('我确认现场安全，允许驱动真实机械臂').check()
  const start = page.waitForRequest('**/api/launch')
  await page.getByRole('button', { name: '开始远程推理（真机）' }).click()
  const body = (await start).postDataJSON()
  expect(body).toMatchObject({ action: 'remote', confirm: true, execute_remote: true, remote_token: 'test-only' })
  expect(Object.keys(body.overrides)).not.toContain('remote.token')
  expect(Object.keys(body.overrides)).not.toContain('inference.execute')
})

test('hybrid mode only maps gripper keys', async ({ page }) => {
  await mockStudio(page)
  const steps: unknown[] = []
  let active = false
  await page.route('**/api/teleop/**', route => {
    const req = route.request()
    if (req.url().endsWith('/start')) active = req.postDataJSON().mode === 'hybrid'
    if (req.url().endsWith('/step')) steps.push(req.postDataJSON().joints)
    return route.fulfill({ json: { active, mode: 'hybrid', step: 0.02, execute: false, message: '演练', action: [] } })
  })
  await page.goto('/setup')
  await page.getByLabel('自定义（主臂 + 键盘夹爪）').check()
  await page.getByLabel('我已确认现场安全、急停可用').check()
  await page.getByRole('button', { name: '开始（演练）' }).click()
  await expect(page.locator('.joint-row')).toHaveCount(1)
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('c')
  await expect.poll(() => steps.length).toBe(1)
  await expect(page.getByRole('button', { name: '张开一步' })).toBeEnabled()
  await page.keyboard.press('o')
  await expect.poll(() => steps).toEqual([{ '6': 0.02 }, { '6': -0.02 }])
})

test('sidebar owns status and completed evaluation never stays selected', async ({ page }) => {
  await mockStudio(page)
  let status = 'completed'
  await page.route('**/api/jobs', route => route.fulfill({ json: [{ ...jobs[0], action: 'evaluate', status }] }))
  await page.goto('/')
  await expect(page.locator('.sidebar .connection').first()).toHaveText('服务正常')
  await expect(page.locator('.sidebar .version')).toBeVisible()
  await expect(page.locator('.brand')).toHaveCSS('text-decoration-line', 'none')
  await expect(page.locator('.topbar')).toHaveCount(0)
  await expect(page.locator('.ribbon-step')).toHaveCount(5)
  await expect(page.locator('.ribbon-step.active')).toHaveCount(0)
  status = 'running'
  await page.reload()
  await expect(page.locator('.ribbon-step.active')).toContainText('评估')
  status = 'completed'
  await page.setViewportSize({ width: 390, height: 840 })
  await expect(page.locator('.sidebar .version')).toBeVisible()
  await expect(page.locator('.ribbon-step.active')).toHaveCount(0, { timeout: 15000 })
})
