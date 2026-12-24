import { expect, test } from '@playwright/test'

test('青柠主题和子侧栏独立持久化，窄屏可展开且不覆盖桌面设置', async ({ page }) => {
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {} },
      '/api/dataset/scan': { datasets: [] },
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
  await page.goto('/inspect')
  const theme = page.getByLabel('外观主题')
  await theme.selectOption('citrus')
  await expect(page.locator('.main')).toHaveCSS('background-image', /gradient/)
  const grip = page.getByRole('separator', { name: '调整子侧边栏宽度' })
  await grip.press('ArrowRight')
  await page.reload()
  await expect(theme).toHaveValue('citrus')
  await expect(grip).toHaveAttribute('aria-valuenow', '268')
  await page.getByLabel('定位数据预览').click()
  await expect(page.locator('[data-layout-id=source]')).toBeHidden()
  await page.getByLabel('收起子侧边栏').click()
  await expect(page.locator('[data-layout-id=source]')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('展开子侧边栏')).toBeVisible()
  await page.setViewportSize({ width: 390, height: 820 })
  await page.getByLabel('展开子侧边栏').click()
  await expect(page.getByLabel('定位数据集参数')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.getByLabel('展开子侧边栏')).toBeVisible()
  await page.getByLabel('恢复默认布局').click()
  await expect(grip).toHaveAttribute('aria-valuenow', '252')
  await theme.selectOption('light')
  await expect(page.locator('.main')).toHaveCSS('background-image', 'none')
})
