import { expect, test, type Page } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const policy = url.searchParams.get('policy') || 'bc'
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc', 'act', 'smolvla'], '/api/jobs': [],
      '/api/config': {
        policy: { name: policy }, dataset: {},
        train: { steps: 100, batch_size: 8, device: 'cuda', gpu_count: 1, lr: 0.001, checkpoint_every: 10,
          ...(policy === 'smolvla' ? { model_sharding: false } : {}),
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
  expect(Object.keys(overrides)).not.toContain('train.model_sharding')
  expect(Object.keys(overrides)).not.toContain('train.distill_teacher')
  expect(Object.keys(overrides)).not.toContain('train.distill_weight')
})

test('SmolVLA 分片限制与数据并行切换，设备和策略不继承分片', async ({ page }) => {
  const policy = page.locator('.policy-select select')
  const sharding = page.getByRole('checkbox', { name: '模型分片' })
  const count = page.getByRole('spinbutton', { name: 'GPU 数量' })
  const batch = page.getByLabel(/Batch size/)
  const device = page.getByRole('combobox', { name: /设备/ })
  const validate = page.getByRole('button', { name: '校验配置' })
  const launch = page.getByRole('button', { name: '开始训练' })
  async function readOverrides() {
    const request = page.waitForRequest('**/api/validate')
    await validate.click()
    return (await request).postDataJSON().overrides
  }
  await openSection(page, '训练调参')
  await expect(sharding).toHaveCount(0)
  await policy.selectOption('smolvla')
  await expect(sharding).toBeVisible()
  await expect(sharding).not.toBeChecked()
  await count.fill('4')
  await sharding.check()
  await expect(count).toHaveValue('2')
  await expect(count).toBeDisabled()
  await expect(page.getByText(/每张卡 .* 个样本/)).toHaveCount(0)
  await expect(page.getByRole('button', { name: '重新估算' })).toBeEnabled()
  await batch.fill('0')
  await expect(validate).toBeDisabled()
  await batch.fill('1')
  await expect(validate).toBeEnabled()
  await openSection(page, '续训')
  await page.getByLabel('恢复权重', { exact: true }).fill('checkpoints/train_config.json')
  await expect(page.getByRole('alert')).toContainText('清空恢复权重')
  await expect(launch).toBeDisabled()
  await page.getByRole('button', { name: '清空恢复权重' }).click()
  await openSection(page, '训练调参')
  await page.locator('.extra-field summary').click()
  const advanced = page.getByLabel(/点分键 JSON/)
  await advanced.fill('{"+train.extra.num_workers":2}')
  await expect(page.getByRole('alert')).toContainText('不支持高级覆盖')
  await expect(validate).toBeDisabled()
  await expect(launch).toBeDisabled()
  await advanced.fill('{}')
  await sharding.uncheck()
  await expect(count).toHaveValue('4')
  await expect(count).toBeEnabled()
  await expect(validate).toBeDisabled()
  await batch.fill('8')
  await expect(page.getByText('每张卡 2 个样本')).toBeVisible()
  expect(await readOverrides()).toMatchObject({ 'train.gpu_count': 4, 'train.model_sharding': false })
  await sharding.check()
  await device.selectOption('cpu')
  await expect(sharding).toHaveCount(0)
  expect(await readOverrides()).toMatchObject({ 'train.gpu_count': 1, 'train.model_sharding': false })
  await device.selectOption('cuda')
  await expect(sharding).not.toBeChecked()
  await sharding.check()
  await policy.selectOption('act')
  await expect(sharding).toHaveCount(0)
  expect(Object.keys(await readOverrides())).not.toContain('train.model_sharding')
  await advanced.fill('{"+train.model_sharding":true}')
  await expect(page.getByRole('alert')).toContainText('模型分片开关')
  await expect(launch).toBeDisabled()
})

const gpus = [
  { index: 0, name: 'GPU A', free_mib: 2048, total_mib: 8192 },
  { index: 1, name: 'GPU B', free_mib: 12000, total_mib: 16384 },
  { index: 2, name: 'GPU C', free_mib: 10000, total_mib: 16384 },
]

test('多卡估算展示空闲显存与每卡批量，只在应用后写入卡数和全局批量', async ({ page }) => {
  await page.route('**/api/models/recommend', route => route.fulfill({ json: {
    gpus, selected_gpus: [1, 2], mode: 'parallel', summary: '并行方案',
    values: { 'train.gpu_count': 2, 'train.device': 'cuda', 'train.batch_size': 12 },
    reasons: [], warnings: [],
  } }))
  await openSection(page, '训练调参')
  await page.getByRole('button', { name: '重新估算' }).click()
  const advice = page.locator('.advice')
  await expect(advice).toContainText('每卡 6 个样本')
  await expect(advice).toContainText('全局批量 12')
  await expect(advice.locator('.gpu')).toHaveCount(3)
  await expect(advice.locator('.gpu').first()).not.toContainText('建议使用')
  await expect(advice.locator('.gpu').last()).toContainText('10000 / 16384')
  await expect(advice.getByText('建议使用')).toHaveCount(2)
  const count = page.getByRole('spinbutton', { name: 'GPU 数量' })
  await expect(count).toHaveValue('1')
  await page.getByRole('button', { name: '应用建议' }).click()
  await expect(count).toHaveValue('2')
  await expect(page.getByLabel(/Batch size/)).toHaveValue('12')
  const request = page.waitForRequest('**/api/validate')
  await page.getByRole('button', { name: '校验配置' }).click()
  expect((await request).postDataJSON().overrides).toMatchObject({ 'train.gpu_count': 2, 'train.batch_size': 12 })
})

test('应用自动分片方案后按分片重新估算，有高级覆盖时不再允许应用', async ({ page }) => {
  await page.route('**/api/models/recommend', route => {
    const body = route.request().postDataJSON()
    const unavailable = body.allow_sharding === false
    return route.fulfill({ json: {
      gpus, selected_gpus: unavailable ? [] : [1, 2], mode: unavailable ? 'unavailable' : 'sharded',
      summary: unavailable ? '分片与覆盖冲突' : body.sharding ? '已按分片估算' : '自动建议分片',
      values: unavailable ? {} : {
        'train.gpu_count': 2, 'train.device': 'cuda', 'train.batch_size': 1, 'train.model_sharding': true,
      },
      reasons: [], warnings: [],
    } })
  })
  await page.locator('.policy-select select').selectOption('smolvla')
  await openSection(page, '训练调参')
  const toggle = page.getByRole('checkbox', { name: '模型分片' })
  const apply = page.getByRole('button', { name: '应用建议' })
  await expect(page.locator('.advice')).toContainText('自动建议分片')
  await expect(toggle).not.toBeChecked()
  await apply.click()
  await expect(toggle).toBeChecked()
  await expect(page.getByLabel(/Batch size/)).toHaveValue('1')
  await expect(page.locator('.advice')).toContainText('已按分片估算')
  await expect(apply).toBeEnabled()
  await page.locator('.extra-field summary').click()
  await page.getByLabel(/点分键 JSON/).fill('{"+train.extra.num_workers":2}')
  await expect(page.locator('.advice')).toContainText('分片与覆盖冲突')
  await expect(apply).toHaveCount(0)
})
