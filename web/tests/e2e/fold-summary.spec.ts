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

test('采集参数收起后描述当前草稿，键盘展开保留输入', async ({ page }) => {
  await page.goto('/record')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  const count = page.getByRole('spinbutton', { name: /轨迹数量/ })
  await count.fill('37')
  await page.getByRole('button', { name: '收起采集参数' }).press('Enter')
  const expand = page.getByRole('button', { name: '展开采集参数', exact: true })
  await expect(expand).toHaveAccessibleDescription('25 FPS · 37 条')
  await expand.press('Space')
  await expect(count).toHaveValue('37')
  await expect(page.locator('.fold-summary')).toHaveCount(0)
})

test('窄屏数据集摘要限制宽度且不回显 URL', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/inspect')
  const repo = page.getByRole('combobox', { name: '数据集 repo_id' })
  const collapse = page.getByRole('button', { name: '收起数据集参数' })
  const expand = page.getByRole('button', { name: '展开数据集参数' })
  const id = 'local/' + 'a'.repeat(80)
  await repo.fill(id)
  await collapse.click()
  await expect(expand).toHaveAccessibleDescription(id)
  expect(await page.evaluate(() => document.body.scrollWidth <= innerWidth)).toBe(true)
  await expand.click()
  await repo.fill('https://example.invalid/private')
  await collapse.click()
  await expect(expand).toHaveAccessibleDescription('')
})

test('远程推理摘要只显示执行模式与角色', async ({ page }) => {
  await page.goto('/inference')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('https://example.invalid/predict')
  await page.locator('input[type=password]').fill('fake')
  await page.getByRole('button', { name: '收起远程推理参数' }).click()
  const expand = page.getByRole('button', { name: '展开远程推理参数' })
  await expect(expand).toHaveAccessibleDescription('只读 · 主机端')
  await expect(expand).not.toContainText(/example|fake/)
})
