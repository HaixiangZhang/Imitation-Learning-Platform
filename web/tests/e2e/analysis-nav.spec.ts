import { expect, test, type Page } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 950 })
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/training-runs': [],
      '/api/config': {
        policy: { name: 'bc' }, dataset: { repo_id: 'local/test', root: '' },
        train: { steps: 100, batch_size: 8, device: 'cpu', lr: 0.0001, checkpoint_every: 10 },
      },
      '/api/dataset/scan': { datasets: [] },
      '/api/models/recommend': { summary: '估算', values: {}, warnings: [], reasons: [] },
      '/api/command': { display: 'example' },
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
})

async function collapseBoth(page: Page) {
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await page.getByRole('button', { name: '收起侧边栏' }).click()
  await expect(page.locator('.dual-focus')).toBeVisible()
}

test('检查页子栏重新展开合并卡并保留草稿', async ({ page }) => {
  await page.goto('/inspect')
  const merge = page.getByRole('link', { name: '定位合并数据集' })
  await merge.press('Enter')
  const input = page.locator('#merge-first')
  await input.fill('data/a')
  await page.getByRole('button', { name: '收起合并数据集' }).click()
  await page.getByRole('link', { name: '定位质量报告' }).click()
  await expect(page.locator('[data-layout-id=quality]')).toBeInViewport()
  await merge.click()
  await expect(input).toBeVisible()
  await expect(input).toHaveValue('data/a')
})

test('训练页双栏将调参置于数据集下方，恢复后仍可调宽', async ({ page }) => {
  await page.goto('/train')
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await page.getByRole('button', { name: '收起训练调参' }).click()
  await page.getByRole('link', { name: '定位训练调参' }).click()
  const tuning = page.locator('[data-layout-id=tuning]')
  await expect(tuning.locator('.fold-content')).toBeVisible()
  await collapseBoth(page)
  const left = (await page.locator('[data-layout-id=parameters]').boundingBox())!
  const below = (await tuning.boundingBox())!
  const right = (await page.locator('[data-layout-id=config]').boundingBox())!
  expect(below.x).toBeCloseTo(left.x)
  expect(below.y).toBeGreaterThan(left.y)
  expect(right.x).toBeGreaterThan(left.x)
  const grip = page.getByRole('separator', { name: '调整调参与建议栏宽度' })
  await expect(grip).toBeHidden()
  await page.getByRole('button', { name: '展开侧边栏' }).click()
  await expect(grip).toBeVisible()
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  await expect(tuning).toBeVisible()
  await expect(page.locator('[data-layout-id=config]')).toBeHidden()
  await expect(grip).toBeHidden()
})

test('实验评估双栏左侧输入右侧曲线，切换后保留草稿', async ({ page }) => {
  await page.goto('/evaluate')
  await page.getByRole('link', { name: '定位评估输入', exact: true }).click()
  const input = page.getByPlaceholder('例如 var/trials/pick_place.json')
  await input.fill('trials.json')
  await page.getByRole('link', { name: '定位训练结果' }).click()
  await collapseBoth(page)
  const form = (await page.locator('[data-layout-id=input]').boundingBox())!
  const plot = (await page.locator('[data-layout-id=training-curve]').boundingBox())!
  expect(plot.y).toBeCloseTo(form.y)
  expect(plot.x).toBeGreaterThan(form.x)
  await expect(input).toHaveValue('trials.json')
})
