import { expect, test } from '@playwright/test'

test('开始采集入口只展开安全确认，键盘定位不发起预检或采集', async ({ page }) => {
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
  await page.getByRole('button', { name: '收起采集时序' }).click()
  await page.getByRole('link', { name: '定位开始采集' }).press('Enter')
  await expect(page.locator('.top-actions')).toBeFocused()
  await expect(page.getByRole('checkbox', { name: /我已确认/ })).not.toBeChecked()
  await expect(page.getByRole('button', { name: '开始采集', exact: true })).toBeDisabled()
  await page.getByRole('link', { name: '定位采集时序', exact: true }).click()
  await expect(count).toHaveValue('37')
  await page.getByRole('link', { name: '定位采集备注' }).click()
  await expect(page.locator('.record-notes')).toHaveJSProperty('open', true)
  expect(writes).toEqual([])
})
