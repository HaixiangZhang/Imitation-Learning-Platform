import { expect, test } from '@playwright/test'

test('环境页保留离线命令，复制提示只出现一次', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ status: 503, json: { error: 'offline' } }))
  await page.goto('/setup')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await expect(page.locator('.setup-index a')).toHaveCount(4)
  await expect(page.locator('.commands-page, .teleop-panel, .docs-page')).toHaveCount(0)
  await page.getByRole('link', { name: '快捷命令' }).click()
  await expect(page.getByText('点击复制', { exact: true })).toHaveCount(1)
  await expect(page.getByRole('button', { name: /前端、采集与测试/ }))
    .toHaveAttribute('title', 'python scripts/check_env.py --web --robot --test')
  await expect(page.getByRole('button', { name: /SmolVLA 检查/ }))
    .toHaveAttribute('title', 'python scripts/check_env.py --policy smolvla')
})

test('扫描由用户触发，文档以安全阅读模式打开，切换分区不丢失草稿', async ({ page }) => {
  let scans = 0
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/api/runtime/scan') scans++
    if (path.startsWith('/api/runtime')) return route.fulfill({ json: {
      checks: { ok: true, lines: [scans ? '已扫描' : '缓存结果'] },
      binding: { kind: 'venv', prefix: '.venv', matches: true },
    } })
    if (path === '/api/docs') return route.fulfill({ json: { files: [{ name: 'ENVIRONMENT.md', size: 128 }] } })
    if (path === '/api/docs/ENVIRONMENT.md') return route.fulfill({ json: {
      name: 'ENVIRONMENT.md', content: '# 环境手册\n<img src=x onerror=alert(1)>',
    } })
    return route.fulfill({ status: 503, json: {} })
  })
  await page.goto('/setup')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const link = (name: string) => page.getByRole('link', { name, exact: true })
  await link('环境与硬件').click()
  await expect(page.getByText('缓存结果')).toBeVisible()
  await expect(page.getByRole('heading', { name: '环境准备', exact: true })).toBeVisible()
  await expect(link('环境与硬件')).toHaveAttribute('aria-current', 'location')
  await expect(page.locator('.setup-index a')).toHaveCount(4)
  await expect(page.getByRole('navigation', { name: '子页面导航' }).getByRole('link')).toHaveCount(4)
  await expect(page.locator('.diagnostics h2')).toHaveText(['环境信息', '硬件信息'])
  await expect(button('手动扫描')).toHaveClass(/primary/)
  await page.goBack()
  await link('环境与硬件').click()
  expect(scans).toBe(0)
  await button('手动扫描').click()
  await expect(page.getByText('已扫描')).toBeVisible()
  expect(scans).toBe(1)
  await link('文档').click()
  await expect(page.locator('.diagnostics')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '文件列表' })).toBeVisible()
  await page.getByRole('button', { name: /ENVIRONMENT.md/ }).click()
  await expect(page.getByRole('heading', { name: '环境手册' })).toBeVisible()
  await expect(page.locator('article img')).toHaveCount(0)
  await button('编辑').click()
  await page.locator('.doc-textarea').fill('草稿')
  await link('环境与硬件').click()
  await expect(link('文档')).not.toHaveAttribute('aria-current', 'location')
  await expect(page.locator('.docs-page')).toHaveCount(0)
  await link('文档').click()
  await expect(page.locator('.doc-textarea')).toHaveValue('草稿')
})

test('离开遥操作先停止并核实会话，未确认时不能隐去控制面板', async ({ page }) => {
  let stops = 0
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/teleop/stop')) stops++
    if (path.endsWith('/teleop/status')) return route.fulfill({ json: {
      active: stops < 2, phase: stops < 2 ? 'keyboard' : 'idle', mode: 'keyboard', step: 0.02, execute: false,
    } })
    return route.fulfill({ json: {} })
  })
  await page.goto('/setup')
  await page.getByRole('link', { name: '遥操作' }).click()
  await expect(page.getByRole('button', { name: '停止遥操作' })).toBeVisible()
  const back = page.getByRole('link', { name: '环境与硬件', exact: true })
  await back.click()
  await expect(page.getByText('尚未确认停止，请核实设备状态。')).toBeVisible()
  await expect(page.locator('.teleop-panel')).toBeVisible()
  await back.click()
  await expect(page.locator('.diagnostics')).toBeVisible()
  await expect(page.locator('.teleop-panel')).toHaveCount(0)
  expect(stops).toBe(2)
})

test('真机活动时导航不能触发自动失能或隐藏控制面板', async ({ page }) => {
  const writes: string[] = []
  await page.route('**/api/**', route => {
    const request = route.request()
    if (request.method() !== 'GET') writes.push(request.url())
    if (request.url().endsWith('/teleop/status')) return route.fulfill({ json: {
      active: true, phase: 'following', mode: 'leader', step: 0.02, execute: true,
    } })
    return route.fulfill({ json: {} })
  })
  await page.goto('/setup?section=teleop')
  const stop = page.getByRole('button', { name: '立即停止并失能' })
  await expect(stop).toBeVisible()
  await page.getByRole('link', { name: '快捷命令', exact: true }).click()
  await expect(page.getByRole('link', { name: '遥操作' })).toHaveAttribute('aria-current', 'location')
  await expect(page.getByText('请先安全结束真机会话并确认失能，再离开遥操作。')).toBeVisible()
  await expect(stop).toBeVisible()
  await page.getByLabel('定位最近运行').click()
  await expect(page.getByLabel('定位环境准备')).toHaveAttribute('aria-current', 'location')
  await expect(stop).toBeVisible()
  expect(writes).toEqual([])
})

test('工作台子页展示完整检查日志，分隔线两侧留白，窄屏改为上下排列', async ({ page }) => {
  const lines = Array.from({ length: 24 }, (_, i) => i + '/very-long-path'.repeat(12))
  await page.setViewportSize({ width: 1500, height: 900 })
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 205, collapsed: false, pages: {} },
      '/api/runtime': { checks: { ok: true, lines } },
      '/api/artifacts': { dataset: {}, weights: {}, jobs: {}, configs: {} },
      '/api/policies': [], '/api/jobs': [],
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
  await page.goto('/')
  const main = page.getByRole('navigation', { name: '主导航' })
  await expect(main.getByRole('link', { name: '环境准备' })).toHaveCount(0)
  await page.getByLabel('定位环境准备').click()
  await expect(page).toHaveURL(/\/setup$/)
  await expect(main.getByRole('link', { name: '工作台' })).toHaveClass(/active/)
  await expect(page.locator('.sub-heading strong')).toHaveText('工作台')
  const log = page.locator('.check-log')
  await expect(log).toContainText(lines[23])
  const hardware = page.getByRole('heading', { name: '硬件信息' })
  const left = (await log.boundingBox())!
  const right = (await hardware.boundingBox())!
  expect(right.x - left.x - left.width).toBeGreaterThanOrEqual(32)
  for (const width of [1500, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await expect.poll(() => log.evaluate(el =>
      el.clientHeight >= el.scrollHeight && el.clientWidth >= el.scrollWidth && el.getBoundingClientRect().right <= innerWidth,
    )).toBe(true)
  }
  expect((await hardware.boundingBox())!.y).toBeGreaterThan((await log.boundingBox())!.y)
  await page.setViewportSize({ width: 1500, height: 900 })
  await page.getByLabel('定位产物').click()
  await expect(page.locator('[data-layout-id=outputs]')).toBeFocused()
})
