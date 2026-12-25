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
      '/api/launch': jobs[1],
      '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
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

test('窄屏选中短线不遮挡文字，删除仅在勾选后显示红框', async ({ page }) => {
  const calls = await mockStudio(page)
  await page.setViewportSize({ width: 360, height: 800 })
  await page.goto('/jobs?id=latest')
  const row = page.getByRole('button', { name: /older/ })
  await row.click()
  await expect(row).toHaveClass(/active/)
  const title = row.locator('.job-title')
  await expect(title).toBeVisible()
  expect((await title.boundingBox())!.x - (await row.boundingBox())!.x).toBeGreaterThanOrEqual(10)
  expect(await row.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)

  const remove = page.getByRole('button', { name: /删除选中的/ })
  await expect(remove).toBeDisabled()
  const red = 'rgb(186, 39, 55)' // 浅色主题 --danger
  await expect(remove).not.toHaveCSS('border-color', red)
  await page.getByTitle('选择 older', { exact: true }).check()
  await expect(remove).toBeEnabled()
  await expect(remove).toHaveCSS('border-color', red)
  page.once('dialog', dialog => dialog.dismiss())
  await remove.click()
  expect(calls).not.toContain('/api/jobs/delete')
})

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
  await page.goto('/setup?section=teleop')
  await page.getByRole('button', { name: '只读检查连接' }).click()
  await expect(page.locator('.teleop-panel')).toContainText('主臂缺少有效位置反馈')
  await page.getByLabel('我已确认现场安全、急停可用').check()
  const start = page.waitForRequest('**/api/teleop/start')
  await page.getByRole('button', { name: '开始（演练）' }).click()
  expect((await start).postDataJSON()).toEqual({ mode: 'leader', execute: false, confirm: true })
})

test('remote motion requires both confirmations and uses dedicated fields', async ({ page }) => {
  const calls = await mockStudio(page)
  let missingChunk = false
  await page.route('**/assets/JobsView-*.js', route => {
    missingChunk = true
    return route.abort()
  }, { times: 1 })
  await page.goto('/inference')
  await page.getByRole('link', { name: '定位远程推理' }).click()
  await page.getByRole('link', { name: '定位连接服务器' }).click()
  await page.getByText('2 · 从工作站连接').click()
  await page.getByRole('button', { name: '填入隧道地址' }).click()
  await expect(page.getByPlaceholder('http://127.0.0.1:9000/predict')).toHaveValue('http://127.0.0.1:9000/predict')
  await page.locator('input[type=password]').fill('test-only')
  await page.getByRole('link', { name: '定位推理确认' }).click()
  await page.getByLabel('真机推理（把动作下发给从臂）').check()
  await expect(page.getByRole('button', { name: /开始远程推理/ })).toBeDisabled()
  await page.getByLabel('我确认现场安全，允许驱动真实机械臂').check()
  const start = page.waitForRequest('**/api/launch')
  await page.getByRole('button', { name: '开始远程推理（真机）' }).click()
  const body = (await start).postDataJSON()
  expect(body).toMatchObject({ action: 'remote', confirm: true, execute_remote: true, remote_token: 'test-only' })
  expect(Object.keys(body.overrides)).not.toContain('remote.token')
  expect(Object.keys(body.overrides)).not.toContain('inference.execute')
  await expect(page).toHaveURL(/jobs\?id=latest/)
  await expect(page.getByRole('button', { name: /older/ })).toBeVisible()
  expect(missingChunk).toBe(false)
  expect(calls.filter(path => path === '/api/launch')).toHaveLength(1)
})

test('hybrid mode only maps gripper keys', async ({ page }) => {
  await mockStudio(page)
  const steps: unknown[] = []
  let active = false
  await page.route('**/api/teleop/**', route => {
    const req = route.request()
    if (req.url().endsWith('/start')) active = req.postDataJSON().mode === 'hybrid'
    if (req.url().endsWith('/step')) steps.push(req.postDataJSON().joints)
    return route.fulfill({ json: { active, phase: active ? 'following' : 'idle', mode: 'hybrid', step: 0.02, execute: false, message: '演练', action: [] } })
  })
  await page.goto('/setup?section=teleop')
  await page.getByLabel('自定义（主臂 + 键盘夹爪）').check()
  await page.getByLabel('我已确认现场安全、急停可用').check()
  await page.getByRole('button', { name: '开始（演练）' }).click()
  await expect(page.locator('.joint-row')).toHaveCount(1)
  await expect(page.getByRole('button', { name: '解除跟随并保持' })).toHaveCount(0)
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

test('live hybrid detaches before a separately confirmed return, and stop interrupts it', async ({ page }) => {
  await mockStudio(page)
  const calls: string[] = []
  const started = 1797498116.3550465
  let round = 0
  let phase = 'following'
  await page.route('**/api/teleop/**', route => {
    const req = route.request()
    const action = req.url().split('/').pop()!
    if (action !== 'status') calls.push(action)
    if (action === 'hold') {
      expect(req.method()).toBe('POST')
      expect(req.postData()).toBeNull()
      phase = 'holding'
    }
    if (action === 'return-zero') {
      expect(req.postDataJSON()).toEqual({ confirm: true, started_at: started, ...(round ? { generation: round } : {}) })
      phase = 'returning'
    }
    if (action === 'cancel-return') {
      expect(req.postDataJSON()).toEqual({ started_at: started, generation: round })
      round++
      phase = 'holding'
    }
    if (action === 'stop') phase = 'idle'
    return route.fulfill({ json: { phase, return_generation: round, active: phase !== 'idle', started_at: started,
      follow_metrics: { hz: 49.8, frames: 50, read_ms: 14, send_ms: 0.4, retries: 0,
        step_clips: [2, 0, 1, 0, 0, 0], travel_clips: [0, 0, 0, 0, 0, 0],
        peak_error_rad: [0.12, 0, 0.13, 0, 0, 0], peak_speed_rad_s: [1, 0, 2, 0, 0, 0] },
      mode: 'hybrid', step: 0.02, execute: true, last_error: null, last_action: null } })
  })
  await page.goto('/setup?section=teleop')
  await expect(page.getByRole('button', { name: '回零并失能' })).toHaveCount(0)
  await page.getByText('跟随监测 · 49.8 Hz · 单步限幅 3 轴次').click()
  await expect(page.locator('.follow-metrics tbody tr')).toHaveCount(6)
  await page.getByRole('button', { name: '解除跟随并保持' }).click()
  await expect(page.getByText('已解除跟随 · 从臂保持当前位置')).toBeVisible()
  await expect(page.locator('.joint-row')).toHaveCount(0)
  await page.keyboard.press('c')
  await page.getByRole('button', { name: '回零并失能' }).click()
  await page.getByRole('button', { name: '取消，继续保持' }).click()
  expect(calls).toEqual(['hold'])
  await page.getByRole('button', { name: '回零并失能' }).click()
  await page.getByRole('button', { name: '确认路径安全，开始回零' }).click()
  await expect(page.getByText('正在回零', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '回零并失能' })).toHaveCount(0)
  await page.getByRole('button', { name: '取消回零' }).click()
  await expect(page.getByText('已解除跟随 · 从臂保持当前位置')).toBeVisible()
  await page.getByRole('button', { name: '回零并失能' }).click()
  await page.getByRole('button', { name: '确认路径安全，开始回零' }).click()
  await expect(page.getByText('正在回零', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '立即停止并失能' }).click()
  await expect(page.getByRole('button', { name: '开始（演练）' })).toBeVisible()
  expect(calls).toEqual(['hold', 'return-zero', 'cancel-return', 'return-zero', 'stop'])
})

test('lost leader never triggers return and stale confirmations cannot authorize another session', async ({ page }) => {
  await mockStudio(page)
  let session = 140.325
  let offline = false
  const writes: string[] = []
  await page.route('**/api/teleop/**', route => {
    const req = route.request()
    if (req.method() !== 'GET') writes.push(req.url())
    if (offline) return route.abort()
    return route.fulfill({ json: { active: true, phase: 'holding', started_at: session, mode: 'hybrid',
      step: 0.02, execute: true, last_error: '主臂位置读取超时', last_action: null } })
  })
  await page.goto('/setup?section=teleop')
  const start = page.getByRole('button', { name: '回零并失能' })
  const confirm = page.getByRole('button', { name: '确认路径安全，开始回零' })
  await expect(page.getByText('主臂位置读取超时', { exact: true })).toBeVisible()
  await start.click()
  await expect(confirm).toBeVisible()
  session += 1
  await expect(confirm).toHaveCount(0)
  await start.click()
  await expect(confirm).toBeVisible()
  offline = true
  await expect(page.getByText(/无法确认设备状态/)).toBeVisible()
  await expect(confirm).toHaveCount(0)
  await expect(start).toHaveCount(0)
  await expect(page.getByRole('button', { name: '立即停止并失能' })).toBeEnabled()
  offline = false
  await expect(start).toBeVisible()
  await expect(confirm).toHaveCount(0)
  expect(writes).toEqual([])
})

test('stopping supersedes a return request still waiting for its response', async ({ page }) => {
  await mockStudio(page)
  let active = true
  let release!: () => void
  const blocked = new Promise<void>(resolve => { release = resolve })
  const status = { active: true, phase: 'holding', started_at: 456.03, mode: 'leader',
    execute: true, step: 0.02, last_error: null, last_action: null }
  await page.route('**/api/teleop/status', route => route.fulfill({ json: active
    ? status : { ...status, phase: 'idle', active, started_at: null, mode: null, execute: false } }))
  await page.route('**/api/teleop/return-zero', async route => {
    await blocked
    return route.fulfill({ json: { ...status, phase: 'returning' } })
  })
  await page.route('**/api/teleop/stop', route => {
    active = false
    return route.fulfill({ json: { active: false, ok: true } })
  })
  await page.goto('/setup?section=teleop')
  await page.getByRole('button', { name: '回零并失能' }).click()
  const response = page.waitForResponse('**/api/teleop/return-zero')
  await page.getByRole('button', { name: '确认路径安全，开始回零' }).click()
  await expect(page.getByText(/已请求回零/)).toBeVisible()
  await page.getByRole('button', { name: '立即停止并失能' }).click()
  const idle = page.getByRole('button', { name: '开始（演练）' })
  await expect(idle).toBeVisible()
  release()
  await (await response).finished()
  await expect(idle).toBeVisible()
  await expect(page.getByRole('button', { name: '立即停止并失能' })).toHaveCount(0)
})

test('idle teleop edits speed without changing follow frequency and resets confirmation', async ({ page }) => {
  await mockStudio(page)
  await page.route('**/api/teleop/status', route => route.fulfill({ json: { active: false, step: 0.02 } }))
  const values = {
    'teleoperator.freq': 50, 'teleop.step': 0.02, 'teleop.max_delta': 0.05,
    'teleop.startup_max_error_rad': 0.2, 'safety.follow_max_lead_rad': 0.30,
    'teleop.leader_read_retries': 2, 'teleop.leader_timeout_s': 0.12,
    'teleop.hold_feedback_timeout_s': 0.12, 'teleop.hold_gripper_tolerance': 0.002,
    'teleop.return_speed_rad_s': 0.2, 'teleop.return_tolerance_rad': 0.02,
    'teleop.return_settle_speed_rad_s': 0.05, 'teleop.return_settle_frames': 3,
    'teleop.return_stall_s': 2, 'teleop.return_timeout_s': 30,
  }
  let saved = false
  await page.route('**/api/teleop/settings', route => {
    if (route.request().method() === 'POST') {
      expect(route.request().postDataJSON()).toEqual({ revision: 'a'.repeat(64), changes: { 'teleop.return_speed_rad_s': 0.3 } })
      values['teleop.return_speed_rad_s'] = 0.3
      saved = true
    }
    return route.fulfill({ json: { revision: (saved ? 'b' : 'a').repeat(64), values } })
  })
  await page.goto('/setup?section=teleop')
  const confirm = page.getByLabel('我已确认现场安全、急停可用')
  await confirm.check()
  await page.getByText('遥操作参数', { exact: true }).click()
  const speed = page.getByLabel('回零速度上限')
  await expect(page.getByLabel('六轴最大目标距离')).toHaveValue('0.3')
  await expect(page.getByLabel(/越界容差|下界容差/)).toHaveCount(0)
  await expect(page.getByText(/六轴绝对跟随/)).toBeVisible()
  await expect(speed).toHaveValue('0.2')
  await speed.fill('0.3')
  await expect(page.getByRole('button', { name: '开始（演练）' })).toBeDisabled()
  await page.getByRole('button', { name: '保存参数' }).click()
  await expect(page.getByText(/已写入配置/)).toBeVisible()
  await expect(confirm).not.toBeChecked()
  await expect(speed).toHaveValue('0.3')
  await expect(page.getByLabel('跟随频率')).toHaveValue('50')
})

test('recording hides policy and only accepts focused keyboard steps', async ({ page }) => {
  await mockStudio(page)
  const job = { ...jobs[1], action: 'record', teleop_mode: 'keyboard', status: 'running', gripper: 'gripper.txt' }
  await page.route('**/api/jobs?*', route => route.fulfill({ json: { items: [job], total: 1, limit: 20, offset: 0 } }))
  await page.route('**/api/detail?id=latest', route => route.fulfill({ json: {
    job, log: '', log_size: 0, metrics: [], artifacts: [],
  } }))
  await page.route('**/api/jobs/latest/record', route => route.fulfill({ json: {
    phase: 'active', token: 'current', cameras: [],
  } }))
  const steps: unknown[] = []
  await page.route('**/api/jobs/latest/step', route => {
    steps.push(route.request().postDataJSON())
    return route.fulfill({ json: { ok: true } })
  })
  await page.goto('/jobs?id=latest')
  for (const selector of ['.job-title', '.detail-title']) {
    await expect(page.locator(selector)).toHaveText('数据采集')
  }
  await page.keyboard.press('a')
  await page.locator('.record-keys').click()
  await page.keyboard.press('d')
  await expect.poll(() => steps).toEqual([{ joint: 2, direction: 1 }])
})

test('本地设备推理默认只读，切换模式或更换模型清除确认', async ({ page }) => {
  await mockStudio(page)
  await page.goto('/inference')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await expect(page.getByText('开始离线回放')).toBeVisible()
  await page.locator('.policy-select select').selectOption('bc')
  await page.getByLabel(/接入从臂和相机/).check()
  await expect(page.getByText('开始本地推理（只读）')).toBeVisible()
  await page.getByLabel('真机推理（把动作下发给从臂）').check()
  const confirm = page.getByLabel('我确认现场安全，允许驱动真实机械臂')
  await confirm.check()
  await page.getByRole('combobox', { name: 'Checkpoint 路径' }).fill('models/bc.pt')
  await expect(confirm).not.toBeChecked()
  await expect(page.getByRole('button', { name: /开始本地推理/ })).toBeDisabled()
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await expect(page.getByText('远程推理使用说明')).toBeVisible()
  await expect(page.getByLabel('真机推理（把动作下发给从臂）')).not.toBeChecked()
  await page.getByRole('button', { name: '本地推理', exact: true }).click()
  await page.getByLabel('真机推理（把动作下发给从臂）').check()
  await confirm.check()
  const start = page.waitForRequest('**/api/launch')
  await page.getByRole('button', { name: '开始本地推理（真机）' }).click()
  expect((await start).postDataJSON()).toMatchObject({ action: 'inference', confirm: true, local_mode: 'execute' })
})

test('运行详情只显示所选内容，切换作业后回到日志', async ({ page }) => {
  await mockStudio(page)
  await page.goto('/jobs?id=latest')
  const group = page.getByRole('group', { name: '运行详情' })
  const logs = page.locator('.log-panel')
  await expect(logs).toBeVisible()
  for (const [name, text] of [['结果', '任务结果'], ['指标', '作业指标'], ['文件', '输出文件'], ['配置', '实际执行命令']]) {
    await group.getByRole('button', { name }).click()
    await expect(page.getByText(text, { exact: true })).toBeVisible()
    await expect(logs).toBeHidden()
  }
  await page.getByRole('button', { name: /older/ }).click()
  await expect(page.locator('.detail-meta')).toContainText('older')
  await expect(logs).toBeVisible()
})
