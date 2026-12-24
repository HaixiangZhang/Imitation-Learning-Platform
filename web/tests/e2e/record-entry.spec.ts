import { expect, test } from '@playwright/test'

test('开始采集入口显示安全确认和预览，键盘定位不发起预检或采集', async ({ page }) => {
  const writes: string[] = []
  const data: Record<string, unknown> = {
    '/api/layout': { width: 205, collapsed: false, pages: {} },
    '/api/policies': ['bc'], '/api/jobs': [],
    '/api/config': { record: { fps: 25, episodes: 12 }, camera: { devices: {} }, robot: { type: 'fake' } },
    '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
    '/api/stream': { cameras: [], remote: {} },
  }
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (route.request().method() !== 'GET' || path === '/api/hardware/preflight') writes.push(path)
    return route.fulfill({ json: data[path] ?? {} })
  })
  await page.goto('/record')
  await page.getByRole('link', { name: '定位采集时序', exact: true }).click()
  const count = page.getByRole('spinbutton', { name: /轨迹数量/ })
  await count.fill('37')
  await expect(page.getByRole('link', { name: '导入已有数据集' })).toHaveCount(0)
  const actions = page.locator('.page-header .page-actions')
  await expect(actions.getByRole('button', { name: '保存参数' })).toBeVisible()
  await expect(actions.getByRole('button', { name: '校验配置' })).toBeVisible()
  await expect(page.locator('.parameters .fold-toggle')).toHaveCount(0)
  const parameters = page.locator('.sub-group').filter({ has: page.getByText('参数', { exact: true }) })
  await expect(parameters.getByLabel('定位相机画面')).toBeVisible()
  await page.getByRole('link', { name: '定位开始采集' }).press('Enter')
  await expect(page.locator('.top-actions')).toBeFocused()
  await expect(page.getByRole('checkbox', { name: /我已确认/ })).not.toBeChecked()
  await expect(actions.getByRole('button', { name: '开始采集', exact: true })).toBeDisabled()
  await expect(page.getByText('待启动', { exact: true })).toBeVisible()
  await expect(page.locator('[data-layout-id="record-preview"]')).toBeVisible()
  await page.getByRole('link', { name: '定位采集时序', exact: true }).click()
  await expect(count).toHaveValue('37')
  await page.getByRole('link', { name: '定位采集备注' }).click()
  await expect(page.locator('.record-notes').getByLabel(/操作者/)).toBeVisible()
  expect(writes).toEqual([])
})

test('启动后自动收起子侧栏，终端与录制画面并排，停止后恢复原布局', async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 900 })
  const job = { id: 'live', action: 'record', status: 'running', created: 1 }
  const data: Record<string, unknown> = {
    '/api/layout': { width: 205, collapsed: false, pages: {} },
    '/api/policies': ['bc'], '/api/jobs': [],
    '/api/config': {
      record: { fps: 25, episodes: 12 }, task: { instruction: '取放' },
      camera: { devices: {} }, robot: { type: 'fake' },
    },
    '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
    '/api/stream': { cameras: [], remote: {} },
    '/api/hardware/preflight': { ok: true }, '/api/launch': job,
    '/api/detail': { job, log: 'live' },
    '/api/jobs/live/record': { phase: 'active', token: 'active', cameras: [] },
  }
  await page.route('**/api/**', route => route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} }))
  await page.goto('/record')
  await page.getByLabel('定位开始采集').click()
  await page.getByRole('checkbox', { name: /我已确认/ }).check()
  await page.getByRole('button', { name: '开始采集', exact: true }).click()
  await expect(page.getByLabel('展开子侧边栏')).toBeVisible()
  const terminal = page.locator('[data-layout-id="record-terminal"]')
  const preview = page.locator('[data-layout-id="record-frames"]')
  await expect(terminal).toBeVisible()
  await expect(preview).toBeVisible()
  await expect(page.locator('.stream')).toHaveCount(0)
  const left = (await terminal.boundingBox())!
  const right = (await preview.boundingBox())!
  expect(right.x).toBeGreaterThanOrEqual(left.x + left.width)
  expect(Math.abs(left.y - right.y)).toBeLessThan(2)
  job.status = 'stopped'
  await expect(page.getByLabel('收起子侧边栏')).toBeVisible()
  await expect(page.getByLabel('定位采集参数')).toHaveAttribute('aria-current', 'location')
  await expect(terminal).toHaveCount(0)
  await page.getByLabel('定位开始采集').click()
  await expect(page.getByRole('checkbox', { name: /我已确认/ })).not.toBeChecked()
})
