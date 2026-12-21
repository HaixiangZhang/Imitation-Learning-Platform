import { expect, test } from '@playwright/test'

test('环境页保留离线命令，复制提示只出现一次', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ status: 503, json: { error: 'offline' } }))
  await page.goto('/setup')
  await expect(page.getByText('点击复制', { exact: true })).toHaveCount(1)
  await expect(page.getByRole('button', { name: /前端、采集与测试/ }))
    .toHaveAttribute('title', 'python scripts/check_env.py --web --robot --test')
  await expect(page.getByRole('button', { name: /SmolVLA 检查/ }))
    .toHaveAttribute('title', 'python scripts/check_env.py --policy smolvla')
})

test('扫描由用户触发，文档以安全阅读模式打开，折叠不丢失草稿', async ({ page }) => {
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
  await expect(page.getByText('缓存结果')).toBeVisible()
  await button('收起硬件信息').click()
  await button('展开硬件信息').click()
  expect(scans).toBe(0)
  await button('手动扫描').click()
  await expect(page.getByText('已扫描')).toBeVisible()
  expect(scans).toBe(1)
  await button('展开文件列表').click()
  await page.getByRole('button', { name: /ENVIRONMENT.md/ }).click()
  await expect(page.getByRole('heading', { name: '环境手册' })).toBeVisible()
  await expect(page.locator('article img')).toHaveCount(0)
  await button('编辑').click()
  await page.locator('.doc-textarea').fill('草稿')
  await button('收起文档 · 已修改').click()
  await button('展开文档 · 已修改').click()
  await expect(page.locator('.doc-textarea')).toHaveValue('草稿')
})
