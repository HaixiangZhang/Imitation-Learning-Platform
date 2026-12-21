import { expect, test, type Page } from '@playwright/test'

async function mockInference(page: Page, available: object) {
  const writes: unknown[] = []
  await page.route('**/api/**', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/dataset/inference') writes.push(request.postDataJSON())
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 220, collapsed: false, pages: {} },
      '/api/policies': ['bc', 'act'],
      '/api/config': {
        dataset: { repo_id: 'unused', root: 'unused', train_fraction: 0.8, val_fraction: 0.1 },
        remote: { server: { port: 9500 } },
      },
      '/api/jobs': [],
      '/api/dataset/available': available,
      '/api/stream': { enabled: true, cameras: [], remote: {} },
    }
    return route.fulfill({ json: data[url.pathname] ?? {} })
  })
  await page.goto('/inference')
  return writes
}

test('离线推理恢复检查记录，切换策略只载入对应权重', async ({ page }) => {
  const writes = await mockInference(page, {
    paths: ['data/a'],
    entries: { 'data/a': { revision: '1', settings: { repo_id: 'local/a', train_fraction: 0.7, val_fraction: 0.2 } } },
    inference: { checkpoints: { bc: 'weights/bc.pt' } },
  })
  const policy = page.locator('.policy-select select')
  const checkpoint = page.getByRole('combobox', { name: 'Checkpoint 路径' })
  await expect(policy).toHaveValue('')
  await expect(page.getByRole('button', { name: '开始离线回放' })).toBeDisabled()
  await expect(page.getByRole('combobox', { name: '数据集 repo_id' })).toHaveValue('local/a')
  await policy.selectOption('bc')
  await expect(checkpoint).toHaveValue('weights/bc.pt')
  await policy.selectOption('act')
  await expect(checkpoint).toHaveValue('')
  await checkpoint.fill('weights/pretrained_model')
  await page.getByRole('button', { name: '保存路径' }).click()
  await expect.poll(() => writes).toEqual([{ root: 'data/a', repo_id: 'local/a', split_file: '', policy: 'act', checkpoint: 'weights/pretrained_model' }])
  await page.getByRole('button', { name: '收起推理参数' }).click()
  await expect(checkpoint).toBeHidden()
  await expect(page.getByText('实时画面', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '测试相机' })).toBeVisible()
})

test('没有检查记录时留空，SSH 转发地址使用配置端口且不保存令牌', async ({ page }) => {
  const writes = await mockInference(page, { paths: [] })
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue('')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByText('2 · 从工作站连接').click()
  await page.getByRole('button', { name: '填入隧道地址' }).click()
  await page.locator('input[type=password]').fill('fake')
  await page.getByRole('button', { name: '保存地址' }).click()
  await expect.poll(() => writes).toEqual([{ url: 'http://127.0.0.1:9500/predict' }])
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('https://example.invalid/predict')
  await expect(page.locator('input[type=password]')).toHaveValue('')
})

test('手填的路径可以恢复，不冒充通过检查的数据集', async ({ page }) => {
  await mockInference(page, {
    paths: [], inference: { root: 'manual', repo_id: 'local/manual', split_file: 'manual/split.json' },
  })
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue('manual')
  await expect(page.getByLabel(/固定划分文件/)).toHaveValue('manual/split.json')
  await expect(page.getByText(/当前没有有效检查记录/)).toBeVisible()
})
