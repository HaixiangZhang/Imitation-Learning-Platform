import { expect, test } from '@playwright/test'

test('青柠主题和子侧栏独立持久化，窄屏可展开且不覆盖桌面设置', async ({ page }) => {
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {} },
      '/api/dataset/scan': { exists: true, datasets: [{ path: 'data/example', name: 'example' }] },
      '/api/dataset/preview': {
        path: 'data/example', exists: true, truncated: true,
        tree: [{ name: 'meta', type: 'dir', children: [{ name: 'info.json', type: 'file', size: 2048 }] }],
      },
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
  await expect(page.getByLabel('定位数据集参数')).toHaveCount(0)
  await expect(page.getByLabel('定位目录结构')).toHaveCount(0)
  const tools = page.locator('.sub-group').filter({ hasText: '工具' })
  await expect(tools.getByRole('link', { name: '定位合并数据集' })).toBeVisible()
  await expect(tools.getByRole('link', { name: '定位修复与删除轨迹' })).toBeVisible()
  await page.getByRole('button', { name: '扫描 data 目录' }).click()
  await page.locator('.scan-row').click()
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue('data/example')
  await page.getByLabel('定位数据预览').click()
  const tree = page.locator('[data-layout-id=preview] [data-layout-id=tree]')
  await expect(tree).toContainText('已截断')
  await expect(tree).toContainText('info.json')
  await expect(tree).toContainText('2.0 KB')
  await expect(page.locator('[data-layout-id=source]')).toBeHidden()
  await page.getByLabel('收起子侧边栏').click()
  await expect(page.locator('[data-layout-id=source]')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('展开子侧边栏')).toBeVisible()
  await page.setViewportSize({ width: 390, height: 820 })
  await page.getByLabel('展开子侧边栏').click()
  await expect(page.getByLabel('定位数据集来源')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.getByLabel('展开子侧边栏')).toBeVisible()
  await page.getByLabel('恢复默认布局').click()
  await expect(grip).toHaveAttribute('aria-valuenow', '252')
  await theme.selectOption('light')
  await expect(page.locator('.main')).toHaveCSS('background-image', 'none')
})

test('收起主导航保留图标路由，子栏独立配色，检查工具整页切换', async ({ page }) => {
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { width: 168, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {} },
      '/api/artifacts': { dataset: {}, weights: {}, jobs: {}, configs: {} },
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
  await page.goto('/')
  await page.getByLabel('收起侧边栏', { exact: true }).click()
  await page.getByRole('navigation', { name: '主导航' }).getByLabel('数据集检查').press('Enter')
  await expect(page).toHaveURL(/\/inspect$/)
  const body = page.locator('.content')
  const panel = page.locator('[data-layout-id=parameters]')
  const source = page.locator('[data-layout-id=source]')
  await expect(source.locator('[data-layout-id=parameters]')).toBeVisible()
  await expect(body.getByRole('button', { name: /^(收起|展开)数据集参数$/ })).toHaveCount(0)
  await expect(panel).toHaveCSS('box-shadow', 'none')
  expect((await panel.boundingBox())!.width).toBeGreaterThan((await body.boundingBox())!.width * 0.85)
  const repo = page.getByRole('combobox', { name: '数据集 repo_id' })
  await repo.fill('local/draft')
  await page.getByLabel('定位质量报告').click()
  await expect(panel).toBeHidden()
  await expect(body.locator('.panel:visible')).toHaveCount(1)
  await page.getByLabel('定位数据集来源').click()
  await expect(repo).toHaveValue('local/draft')
  await page.getByLabel('收起子侧边栏').click()
  await expect(source.locator('[data-layout-id=parameters]')).toHaveCount(0)
  await expect(repo).toHaveValue('local/draft')
  expect((await panel.boundingBox())!.x).toBeLessThan((await source.boundingBox())!.x)
  await expect(panel).toHaveCSS('border-top-width', '0px')
  await expect(panel).toHaveCSS('resize', 'both')
  for (const theme of ['light', 'dark', 'citrus']) {
    await page.getByLabel('外观主题').selectOption(theme)
    const bg = await page.locator('.sidebar').evaluate(el => getComputedStyle(el).backgroundColor)
    await expect(page.locator('.sub-sidebar')).not.toHaveCSS('background-color', bg)
  }
})

test('推理页选择功能时隐藏参数，离线不提供相机入口', async ({ page }) => {
  await page.route('**/api/**', route => {
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {}, inference: {} },
    }
    return route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} })
  })
  await page.goto('/inference')
  await expect(page.getByLabel('定位相机画面')).toHaveCount(0)
  await page.getByLabel('定位回放操作').click()
  await expect(page.getByText('开始离线回放')).toBeVisible()
  const hardware = page.getByLabel(/接入从臂和相机/)
  await expect(hardware).toBeHidden()
  await expect(page.getByLabel('定位推理参数')).toHaveCount(0)
  await expect(page.getByRole('group', { name: '推理模式' })).toHaveCount(0)
  await expect(page.getByLabel('定位远程推理')).toBeVisible()
  await page.getByLabel('定位本地推理').press('Enter')
  await hardware.check()
  await page.getByLabel('定位相机画面').click()
  await expect(page.getByRole('button', { name: '测试相机' })).toBeVisible()
  await expect(hardware).toBeHidden()
  await page.getByLabel('定位推理确认').click()
  await expect(page.getByLabel('真机推理（把动作下发给从臂）')).not.toBeChecked()
})
