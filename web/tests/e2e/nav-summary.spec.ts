import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  const data: Record<string, unknown> = {
    '/api/layout': { start: '/', width: 205, collapsed: false, pages: {} },
    '/api/policies': ['bc'], '/api/jobs': [],
    '/api/config': {
      dataset: {}, record: { fps: 25, episodes: 12 }, camera: { devices: {} }, robot: { args: {} },
    },
    '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
    '/api/stream': { cameras: [], remote: {} },
    '/api/dataset/available': { paths: [] },
    '/api/dataset/scan': { exists: true, datasets: [] },
  }
  await page.route('**/api/**', route => route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} }))
})

test('键盘切换采集分区保留输入并更新摘要', async ({ page }) => {
  await page.goto('/record')
  const timing = page.getByLabel('定位采集时序')
  await timing.press('Enter')
  const count = page.getByRole('spinbutton', { name: /轨迹数量/ })
  await count.fill('37')
  await page.getByLabel('定位采集参数').press('Enter')
  await expect(timing).toContainText('37 条')
  await timing.press('Enter')
  await expect(count).toHaveValue('37')
  await expect(page.locator('.sub-link svg')).toHaveCount(0)
})

test('窄屏数据集摘要限制宽度且不回显 URL', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/inspect')
  const repo = page.getByRole('combobox', { name: '数据集 repo_id' })
  const id = 'local/' + 'a'.repeat(80)
  await repo.fill(id)
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  expect(await page.evaluate(() => document.body.scrollWidth <= innerWidth)).toBe(true)
  await repo.fill('https://example.invalid/private')
  await expect(page.getByLabel('定位数据集来源')).not.toContainText('example.invalid')
})

test('远程推理摘要只显示执行模式与角色', async ({ page }) => {
  await page.goto('/inference')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('https://example.invalid/predict')
  await page.locator('input[type=password]').fill('fake')
  const summary = page.getByLabel('定位远程推理参数')
  await expect(summary).toContainText('只读 · 主机端')
  await expect(summary).not.toContainText(/example|fake/)
})
