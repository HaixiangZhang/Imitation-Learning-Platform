import { expect, test, type Page } from '@playwright/test'

test.use({ viewport: { width: 1440, height: 900 } })

test.beforeEach(async ({ page }) => {
  const job = {
    id: 'run-a', action: 'train', policy: 'bc', status: 'completed', created: 1, command: [],
  }
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 205, collapsed: false, pages: {} },
      '/api/health': { ok: true },
      '/api/policies': ['bc'],
      '/api/artifacts': { dataset: {}, weights: {}, jobs: {}, configs: {} },
      '/api/jobs': url.search ? { items: [job], total: 1, offset: 0, limit: 20 } : [job],
      '/api/detail': { job, log: '已完成', log_size: 9, metrics: [], artifacts: [] },
      '/api/config/workspace': {
        policy: 'bc', policies: ['bc'], config: {},
        files: [{ path: 'bc.yaml', name: 'bc.yaml', content: 'steps: 80\n', hash: 'test' }],
        params: [{
          path: 'train.steps', local_path: 'steps', file: 'bc.yaml', line: 1, column: 1,
          value: 80, kind: 'number', tag: 'tune', editable: true, shared: false, protected: false, used_by: ['bc'],
        }],
      },
      '/api/config/preview': { ok: true, config: {} },
    }
    return route.fulfill({ json: data[url.pathname] ?? {} })
  })
})

async function collapseMain(page: Page, layout: string) {
  if (layout === '.dashboard-grid') await page.getByRole('button', { name: '收起子侧边栏' }).click()
  else await expect(page.locator('.sub-sidebar')).toHaveCount(0)
  await page.getByRole('button', { name: '收起侧边栏', exact: true }).click()
  await expect.poll(() => page.locator(layout).evaluate(el =>
    getComputedStyle(el).gridTemplateColumns.split(' ').length,
  )).toBe(2)
}

test('工作台定位产物后收起双栏，最近运行与产物并列', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('link', { name: '定位产物' }).click()
  await expect(page.locator('[data-layout-id="outputs"]')).toBeFocused()
  await expect(page.locator('[data-layout-id="outputs"]')).toBeInViewport()
  await collapseMain(page, '.dashboard-grid')
})

test('运行记录收放主栏时保留勾选、任务详情和深链接', async ({ page }) => {
  await page.goto('/jobs?id=run-a')
  await expect(page.locator('.detail-meta')).toContainText('run-a')
  await page.locator('.content').getByTitle('选择 run-a').check()
  await collapseMain(page, '.jobs-layout')
  await expect(page.locator('.jobs-layout').getByTitle('选择 run-a')).toBeChecked()
  await page.getByRole('button', { name: '展开侧边栏' }).click()
  await expect(page.locator('.content').getByTitle('选择 run-a')).toBeChecked()
  await expect(page.locator('.detail-meta')).toContainText('run-a')
  await expect(page).toHaveURL(/\/jobs\?id=run-a$/)
})

test('配置中心收放主栏时保留筛选和编辑草稿', async ({ page }) => {
  await page.goto('/config')
  const placeholder = '搜索参数路径、文件名或值'
  await page.locator('.content').getByPlaceholder(placeholder).fill('steps')
  const editor = page.locator('.cm-content')
  await editor.click()
  await page.keyboard.press('Control+End')
  await page.keyboard.type('# draft')
  await expect(page.locator('.status-dirty')).toContainText('1 个文件未保存')
  await collapseMain(page, '.config-layout')
  await expect(page.locator('.config-layout').getByPlaceholder(placeholder)).toHaveValue('steps')
  await page.getByRole('button', { name: '展开侧边栏' }).click()
  await expect(page.locator('.content').getByPlaceholder(placeholder)).toHaveValue('steps')
  await expect(editor).toContainText('# draft')
  await expect(page.locator('.status-dirty')).toContainText('1 个文件未保存')
})

test('从管理页返回实验页时恢复子导航，小屏管理页单列显示', async ({ page }) => {
  await page.goto('/jobs?id=run-a')
  await expect(page.locator('.detail-meta')).toContainText('run-a')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.locator('.jobs-layout').evaluate(el =>
    getComputedStyle(el).gridTemplateColumns.split(' ').length,
  )).toBe(1)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.getByRole('link', { name: '工作台', exact: true }).click()
  await expect(page.getByLabel('定位最近运行')).toBeVisible()
  await page.getByRole('link', { name: '配置中心', exact: true }).click()
  await expect(page.locator('.config-layout')).toBeVisible()
  await expect(page.locator('.sub-sidebar')).toHaveCount(0)
})
