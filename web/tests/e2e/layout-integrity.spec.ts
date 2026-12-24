import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/config': { dataset: {}, record: {}, camera: { devices: {} }, robot: { args: {} } }, '/api/jobs': [],
      '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
      '/api/stream': { cameras: [], remote: {} },
      '/api/dataset/scan': { exists: true, datasets: [] },
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
})

test('保存侧栏、分栏和卡片后刷新恢复，允许重置', async ({ page }) => {
  let stored = { width: 232, collapsed: false, pages: {} }
  await page.route('**/api/layout', route => {
    if (route.request().method() === 'POST') {
      const { width, collapsed, page, layout } = route.request().postDataJSON()
      expect(page).toBe('/inspect')
      expect(width).toBe(248)
      expect(layout.panels.source.height).toBe(274)
      expect(layout.split).toBeGreaterThan(280)
      stored = { width, collapsed, pages: { [page]: layout } }
    }
    return route.fulfill({ json: stored })
  })
  await page.goto('/inspect')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  const side = page.getByRole('separator', { name: '调整侧边栏宽度' })
  const panel = page.locator('[data-layout-id="source"]')
  await page.getByRole('separator', { name: '调整左右栏宽度' }).press('ArrowRight')
  await side.press('ArrowRight')
  await panel.evaluate(el => { el.style.height = '274px' })
  await page.getByRole('button', { name: '保存当前布局' }).click()
  await expect(page.getByText(/已将侧边栏/)).toBeVisible()
  await page.reload()
  await expect(side).toHaveAttribute('aria-valuenow', '248')
  await expect(panel).toHaveCSS('height', '274px')
  await expect(page.locator('.wide-layout')).toHaveClass(/split-adjusted/)
  await side.press('ArrowRight')
  await panel.evaluate(el => { el.style.height = '344px' })
  await page.getByRole('button', { name: '恢复默认布局' }).click()
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await expect(side).toHaveAttribute('aria-valuenow', '248')
  await expect(panel).toHaveCSS('height', '274px')
  await expect(page.locator('.wide-layout')).toHaveClass(/split-adjusted/)
})

test('清理前确认候选目录，取消不提交，清理后刷新', async ({ page }) => {
  let count = 0
  const root = 'data/recordings/empty'
  await page.route('**/api/dataset/integrity', r => r.fulfill({ json: { revision: 'abc', items: [
    { root, status: 'incomplete', reasons: ['没有帧'], cleanable: true, operation: 'delete' },
    { root: 'data/recordings/partial', status: 'incomplete', reasons: ['缺视频'], cleanable: true, operation: 'quarantine' },
    { root: 'data/recordings/unknown', status: 'unknown', reasons: [], cleanable: false },
  ] } }))
  await page.route('**/api/dataset/cleanup', r => {
    count++
    expect(r.request().postDataJSON()).toEqual({ revision: 'abc', confirm: true })
    return r.fulfill({ json: { deleted: [root], quarantined: { 'data/recordings/partial': 'data/recordings/.incomplete/abc/partial' } } })
  })
  await page.goto('/inspect')
  await page.getByRole('link', { name: '定位数据集来源', exact: true }).click()
  const clean = page.getByRole('button', { name: '一键清理不完整数据集' })
  await expect(clean).toBeDisabled()
  await page.getByRole('button', { name: '检查完整性' }).click()
  await expect(page.getByText('缺视频')).toBeVisible()
  page.once('dialog', async dialog => {
    expect(dialog.message()).toContain(root)
    expect(dialog.message()).toContain('移入隔离区   data/recordings/partial')
    expect(dialog.message()).not.toContain('unknown')
    await dialog.dismiss()
  })
  await clean.click()
  expect(count).toBe(0)
  page.once('dialog', dialog => dialog.accept())
  await clean.click()
  await expect(page.getByText(/已清理 1 个/)).toBeVisible()
  await expect(clean).toBeDisabled()
  expect(count).toBe(1)
})

test('实际拖动后跨页保存，从工作台重新打开并恢复各页布局', async ({ page }) => {
  let saved = { width: 232, collapsed: false, pages: {}, start: '/' }
  await page.route('**/api/layout', async route => {
    if (route.request().method() === 'POST') {
      const { width, collapsed, changes, page: start } = route.request().postDataJSON()
      saved = { width, collapsed, pages: changes, start }
    }
    await route.fulfill({ json: saved })
  })
  await page.goto('/inspect')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  const panel = page.locator('[data-layout-id="source"]')
  const grip = page.getByRole('separator', { name: '调整左右栏宽度' })
  await grip.press('ArrowRight')
  const box = (await panel.boundingBox())!
  await page.mouse.move(box.x + box.width - 4, box.y + box.height - 4)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width - 48, box.y + box.height + 80, { steps: 8 })
  await page.mouse.up()
  const resized = (await panel.boundingBox())!
  expect(resized.height).toBeGreaterThan(box.height + 50)
  await page.getByRole('link', { name: '数据采集' }).click()
  await page.getByRole('button', { name: '收起采集参数' }).click()
  await page.getByRole('button', { name: '保存当前布局' }).click()
  await expect(page.getByText(/已将侧边栏/)).toBeVisible()
  await page.goto('/')
  await expect(page).toHaveURL(/\/record$/)
  await expect(page.getByRole('button', { name: '展开采集参数' })).toBeVisible()
  await page.getByRole('link', { name: '数据集检查' }).click()
  await expect(panel).toHaveCSS('height', Math.round(resized.height) + 'px')
  await expect(page.locator('.wide-layout')).toHaveClass(/split-adjusted/)
  await page.reload()
  await expect(panel).toHaveCSS('height', Math.round(resized.height) + 'px')
})

test('外观独立于布局，跟随系统并在刷新后保留用户选择', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto('/inspect')
  await expect(page).toHaveTitle('数据集检查 · ILBench')
  const picker = page.getByLabel('外观主题')
  const html = page.locator('html')
  await expect(picker).toHaveValue('light')
  const first = await page.locator('body').evaluate(el => getComputedStyle(el).backgroundColor)
  await picker.selectOption('system')
  await expect(html).toHaveAttribute('data-theme', 'dark')
  await expect(page.locator('body')).not.toHaveCSS('background-color', first)
  await page.emulateMedia({ colorScheme: 'light' })
  await expect(html).toHaveAttribute('data-theme', 'light')
  await picker.selectOption('dark')
  await page.reload()
  await expect(picker).toHaveValue('dark')
  await expect(html).toHaveAttribute('data-theme', 'dark')
  await page.getByRole('button', { name: '收起侧边栏' }).click()
  await picker.selectOption('light')
  await expect(html).toHaveAttribute('data-theme', 'light')
})

test('纯白工作区与灰色侧栏分离，桌面与窄屏都能收起文字并保留图标', async ({ page }) => {
  await page.goto('/inspect')
  const sidebar = page.locator('.sidebar')
  const nav = page.getByRole('navigation', { name: '主导航' })
  const main = page.locator('.main')
  await expect(main).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(sidebar).not.toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(main).not.toHaveCSS('border-top-left-radius', '0px')
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 800 })
    await page.getByRole('button', { name: '收起侧边栏' }).click()
    await expect(nav).toBeVisible()
    await expect(nav.getByRole('link')).toHaveCount(9)
    await expect(nav.locator('.nav-item span').first()).toBeHidden()
    await expect(nav.locator('.nav-icon').first()).toBeVisible()
    await page.getByRole('button', { name: '展开侧边栏' }).click()
    await expect(nav).toBeVisible()
    await expect(page.getByRole('heading', { name: '数据集检查' })).toBeVisible()
  }
})

test('工作台首次使用指南保留实验流程，标题区不重复展示入口', async ({ page }) => {
  await page.route('**/api/artifacts*', r => r.fulfill({ json: { dataset: {}, weights: {}, jobs: {}, configs: {} } }))
  await page.goto('/')
  const guide = page.getByRole('region', { name: '使用说明' })
  await expect(guide).toContainText('首次使用请先前往环境准备')
  await expect(guide.locator('.ribbon-step')).toHaveCount(5)
  await expect(page.locator('.page-header a')).toHaveCount(0)
  await guide.getByRole('link', { name: '环境准备' }).click()
  await expect(page).toHaveURL(/\/setup$/)
})

test('拖动侧栏无蓝色竖线，仍能调整宽度', async ({ page }) => {
  await page.goto('/inspect')
  const side = page.getByRole('separator', { name: '调整侧边栏宽度' })
  const box = (await side.boundingBox())!
  const x = box.x + box.width / 2
  await page.mouse.move(x, 160)
  await page.mouse.down()
  await page.mouse.move(x + 30, 160)
  await expect(side).toHaveAttribute('aria-valuenow', '262')
  expect(await side.evaluate(el => getComputedStyle(el, '::before').content)).toBe('none')
  await page.mouse.up()
})
