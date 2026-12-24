import { expect, test, type Page } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const policy = url.searchParams.get('policy') || 'bc'
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc', 'act'], '/api/jobs': [],
      '/api/config': {
        policy: { name: policy }, dataset: {},
        train: { steps: 100, batch_size: 8, device: 'cuda', gpu_count: 1, lr: 0.001, checkpoint_every: 10,
          ...(policy === 'bc' ? { distill_teacher: null, distill_weight: 0.5 } : {}) },
      },
      '/api/models/checkpoints': { candidates: [{ path: 'resume/bc.pt', status: 'ok', detail: '训练检查点' }] },
      '/api/models/recommend': { values: {}, warnings: [], reasons: [] },
      '/api/command': { display: 'train' },
    }
    return route.fulfill({ json: data[url.pathname] ?? {} })
  })
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  await page.getByRole('combobox', { name: '数据集 repo_id' }).fill('local/demo')
})

async function openSection(page: Page, title: string) {
  await page.getByRole('link', { name: '定位' + title, exact: true }).click()
  await expect(page.locator('.train-layout .panel:visible')).toHaveCount(title === '训练调参' ? 3 : 1)
  await expect(page.getByRole('button', { name: '校验配置' })).toBeVisible()
  await expect(page.getByRole('button', { name: '开始训练' })).toBeVisible()
}

test('多卡续训与动作蒸馏共享同一组参数，非法输入阻止提交', async ({ page }) => {
  await openSection(page, '训练调参')
  const gpu = page.getByRole('spinbutton', { name: 'GPU 数量' })
  await expect(gpu).toHaveValue('1')
  await gpu.fill('1.5')
  await expect(page.getByText('GPU 数量必须是正整数。')).toBeVisible()
  await gpu.fill('3')
  await expect(page.getByText(/必须是正整数且能被 GPU 数量整除/)).toBeVisible()
  await expect(page.getByRole('button', { name: '开始训练' })).toBeDisabled()
  await gpu.fill('2')
  await expect(page.getByText('每张卡 4 个样本')).toBeVisible()
  await openSection(page, '续训')
  await page.getByRole('button', { name: '选择恢复权重' }).click()
  await page.getByRole('button', { name: /训练检查点/ }).click()
  await openSection(page, '蒸馏')
  await page.getByLabel('教师权重', { exact: true }).fill('teacher/bc.json')
  await expect(page.getByText('教师权重需为本地 BC .pt 文件。')).toBeVisible()
  await page.getByLabel('教师权重', { exact: true }).fill('teacher/bc.pt')
  const weight = page.getByLabel('蒸馏权重', { exact: true })
  await expect(weight).toHaveValue('0.5')
  for (const value of ['0', '1.1']) {
    await weight.fill(value)
    await expect(page.getByRole('button', { name: '校验配置' })).toBeDisabled()
  }
  await weight.fill('1')
  await openSection(page, '训练调参')
  const request = page.waitForRequest('**/api/validate')
  await page.getByRole('button', { name: '校验配置' }).click()
  expect((await request).postDataJSON().overrides).toMatchObject({
    'train.gpu_count': 2, 'train.batch_size': 8, 'train.resume': 'resume/bc.pt',
    'train.distill_teacher': 'teacher/bc.pt', 'train.distill_weight': 1,
  })
})

test('CPU 不使用多卡，策略切换不携带 BC 教师', async ({ page }) => {
  await openSection(page, '蒸馏')
  await page.getByLabel('教师权重', { exact: true }).fill('teacher/bc.pt')
  await page.locator('.policy-select select').selectOption('act')
  await expect(page.getByText(/仅 BC 支持动作蒸馏/)).toBeVisible()
  await openSection(page, '训练调参')
  const gpu = page.getByRole('spinbutton', { name: 'GPU 数量' })
  await gpu.fill('4')
  await page.getByRole('combobox', { name: /设备/ }).selectOption('cpu')
  await expect(gpu).toBeHidden()
  const request = page.waitForRequest('**/api/validate')
  await page.getByRole('button', { name: '校验配置' }).click()
  const overrides = (await request).postDataJSON().overrides
  expect(overrides).toMatchObject({ 'train.device': 'cpu', 'train.gpu_count': 1 })
  expect(Object.keys(overrides)).not.toContain('train.distill_teacher')
  expect(Object.keys(overrides)).not.toContain('train.distill_weight')
})
