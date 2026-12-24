import { expect, test, type Page } from '@playwright/test'

const imported = 'data/recordings/旧数据 & 1'
const base = 'models/smolvla_base'
const alternative = 'models/smolvla_2'
const checkpoint = 'var/jobs/train/output/checkpoints/100/pretrained_model/train_config.json'

async function mockTraining(page: Page) {
  const calls: { path: string; body: any }[] = []
  await page.route('**/api/**', route => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.slice(4)
    const body = req.postDataJSON()
    const policy = url.searchParams.get('policy') || body?.policy || 'bc'
    calls.push({ path, body })
    const config = {
      dataset: { root: 'data/old', repo_id: 'local/example', split_file: 'old/split.json' },
      train: { steps: 50000, batch_size: 8, device: 'cuda', lr: 0.0001, checkpoint_every: 1000, resume: null },
      policy: { name: policy, pretrained: policy === 'smolvla' ? base : null },
    }
    const data: Record<string, unknown> = {
      '/layout': { start: '/', width: 220, collapsed: false, pages: {} },
      '/config': config, '/policies': ['bc', 'smolvla'], '/jobs': [],
      '/dataset/preview': { path: body?.root, exists: true },
      '/models/scan': { policy, models_dir: '/projects/Robot Station/models', needs_pretrained: policy === 'smolvla', candidates: [
        { name: 'base', path: base, status: 'ok', detail: '已检查' },
        { name: 'new', path: alternative, status: 'ok', detail: '分片齐全' },
        { name: 'bad', path: 'models/broken', status: 'incomplete', detail: '缺少分片' },
      ] },
      '/models/checkpoints': { policy, candidates: policy === 'bc' ? [] : [
        { name: 'train', path: checkpoint, status: 'ok', detail: '可继续训练' },
      ] },
      '/models/recommend': { summary: policy + ' 硬件估算', values: { 'train.batch_size': 2, 'train.lr': 0.00005 },
        reasons: ['显存余量'], warnings: ['建议先试跑'] },
      '/models/dependency': { path: body?.dependency, backup: 'var/backups' },
      '/terminal': { terminal: 'mock' },
      '/command': { display: JSON.stringify(body?.overrides) }, '/validate': config,
    }
    return route.fulfill({ json: data[path] ?? {} })
  })
  return calls
}

test('导入路径后切换策略，选择已检查的模型与权重，建议需手动应用', async ({ page }) => {
  const calls = await mockTraining(page)
  await page.goto('/inspect')
  await expect(page.getByLabel(/本地路径/)).toHaveValue('')
  await page.getByLabel(/本地路径/).fill(imported)
  await page.getByRole('button', { name: '导入到模型训练' }).click()
  await expect(page.getByRole('heading', { name: '模型训练' })).toBeVisible()
  await page.locator('.policy-select select').selectOption('smolvla')
  const model = page.getByLabel('底模路径', { exact: true })
  await expect(model).toHaveValue('')
  await expect(page.getByLabel(/本地路径/)).toHaveValue(imported)
  await expect(page.getByLabel(/固定划分文件/)).toHaveValue('')
  await page.getByRole('button', { name: '选择底模' }).click()
  await expect(page.getByRole('button', { name: /缺少分片/ })).toBeDisabled()
  await page.getByRole('button', { name: /分片齐全/ }).click()
  await expect(model).toHaveValue(alternative)
  await page.getByRole('link', { name: '定位训练调参' }).click()
  const batch = page.getByLabel(/Batch size/)
  await batch.fill('6')
  await expect(page.getByText('smolvla 硬件估算')).toBeVisible()
  expect(calls.filter(c => c.path === '/models/recommend').at(-1)?.body).toEqual({
    policy: 'smolvla', root: imported, pretrained: alternative,
  })
  await expect(batch).toHaveValue('6')
  await page.getByText('估算依据').click()
  await expect(page.getByText('显存余量')).toBeVisible()
  const actions = page.locator('[data-layout-id=config] .panel-head')
  await expect(actions.getByRole('button')).toHaveText(['应用建议', '重新估算'])
  await actions.getByRole('button', { name: '应用建议' }).click()
  await expect(batch).toHaveValue('2')
  await page.getByRole('link', { name: '定位续训' }).click()
  await page.getByRole('button', { name: '选择恢复权重' }).click()
  await page.getByRole('button', { name: /可继续训练/ }).click()
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(page.getByText(/恢复原生训练/)).toBeVisible()
  await expect(actions.getByRole('button', { name: '应用建议' })).toHaveCount(0)
  await expect(page.getByLabel('恢复权重', { exact: true })).toHaveValue(checkpoint)
  await page.getByRole('button', { name: '校验配置' }).click()
  await expect.poll(() => calls.find(c => c.path === '/validate')?.body.overrides).toMatchObject({
    'dataset.root': imported, 'dataset.split_file': null, 'policy.pretrained': alternative,
    'train.batch_size': 2, 'train.lr': 0.00005, 'train.resume': checkpoint,
  })
  expect(calls.some(c => c.path === '/launch' || c.path === '/terminal')).toBe(false)
})

test('新请求替换晚到的建议，扫描失败仍允许手填，窄栏不溢出', async ({ page }) => {
  await mockTraining(page)
  let release!: () => void
  const delayed = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/models/recommend', async route => {
    const stale = route.request().postDataJSON().root === null
    if (stale) await delayed
    return route.fulfill({ json: { summary: stale ? '旧建议' : '新建议', values: { 'train.steps': stale ? 1 : 20 },
      reasons: [], warnings: [] } })
  })
  await page.route('**/api/models/checkpoints?*', r => r.fulfill({ status: 500, json: { error: '目录不可读' } }))
  const first = page.waitForRequest('**/api/models/recommend')
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  await first
  const oldResponse = page.waitForResponse(res => res.url().endsWith('/models/recommend') &&
    res.request().postDataJSON().root === null)
  await page.getByLabel(/本地路径/).fill(imported)
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(page.getByText('新建议')).toBeVisible()
  release()
  await oldResponse
  await expect(page.getByText('新建议')).toBeVisible()
  await page.getByRole('link', { name: '定位续训' }).click()
  await expect(page.getByText(/目录不可读/)).toBeVisible()
  await page.getByLabel('恢复权重', { exact: true }).fill('var/outputs/local.pt')
  await page.setViewportSize({ width: 390, height: 820 })
  const fields = page.locator('.training-fields')
  await expect(fields).toHaveCount(2)
  expect(await fields.evaluateAll(items => items.every(el => el.scrollWidth <= el.clientWidth + 1))).toBe(true)
})

test('训练页区分策略与配套目录，打开文件夹不传用户路径', async ({ page }) => {
  const calls = await mockTraining(page)
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('smolvla')
  await page.getByText('模型目录结构建议').click()
  const guide = page.locator('.folder-guide')
  await expect(guide).toContainText('models/smolvla_base')
  await expect(page.getByText('底模状态')).toHaveCount(0)
  await expect(guide.locator('.branch')).toHaveCount(2)
  await expect(guide).toContainText('vlm_model_name')
  await expect(guide).toContainText('tokenizer_name')
  await expect(page.getByLabel('配套模型路径')).toHaveValue('')
  await page.getByRole('button', { name: '选择底模' }).click()
  await page.getByRole('button', { name: /已检查/ }).click()
  await guide.getByText('填入建议路径').click()
  const dependency = '/projects/Robot Station/models/SmolVLM2-500M-Video-Instruct'
  await expect(page.getByLabel('配套模型路径')).toHaveValue(dependency)
  await guide.getByText('保存配套路径').click()
  await expect.poll(() => calls.find(c => c.path === '/models/dependency')?.body).toEqual({ base, dependency })
  await page.getByLabel('底模路径', { exact: true }).fill('/tmp/custom')
  await page.getByRole('button', { name: '打开文件夹' }).click()
  await expect.poll(() => calls.filter(c => c.path === '/models/open-folder')).toEqual([
    { path: '/models/open-folder', body: {} },
  ])
  await page.route('**/api/models/open-folder', r => r.fulfill({ status: 400, json: { error: '请手动打开 models/' } }))
  await page.getByRole('button', { name: '打开文件夹' }).click()
  await expect(page.getByRole('alert').filter({ hasText: '请手动打开' })).toBeVisible()
  await expect(page.getByLabel('底模路径', { exact: true })).toHaveValue('/tmp/custom')
})

test('默认留空，保留历史记录，支持下拉切换与手动编辑', async ({ page }) => {
  await mockTraining(page)
  await page.route('**/api/dataset/available', r => r.fulfill({ json: { paths: ['data/new', 'data/other'] } }))
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  const root = page.getByRole('combobox', { name: '本地路径' })
  await expect(root).toHaveValue('')
  await expect(page.getByLabel(/固定划分文件/)).toHaveValue('')
  await root.click()
  await page.getByRole('option', { name: 'data/other' }).click()
  await expect(root).toHaveValue('data/other')
  await root.fill('data/manual')
  await page.locator('.policy-select select').selectOption('smolvla')
  await expect(root).toHaveValue('data/manual')
  await page.goto('/train?root=data/imported')
  await expect(root).toHaveValue('data/imported')
})

test('检查与训练共用单列路径、标识历史和实际划分参数', async ({ page }) => {
  const calls = await mockTraining(page)
  await page.goto('/inspect')
  await expect(page.getByRole('button', { name: '校验配置' })).toHaveCount(0)
  await page.getByRole('link', { name: '定位数据集来源' }).click()
  await expect(page.locator('[data-layout-id="source"] > header')).toContainText('检查完整性')
  await expect(page.getByRole('link', { name: '定位数据集参数' })).toHaveCount(0)
  await expect(page.locator('[data-layout-id=source] [data-layout-id=parameters] .form-actions')).toContainText('导入到模型训练')
  await expect(page.getByRole('button', { name: '导入到模型训练' })).toBeVisible()
  const repo = page.getByRole('combobox', { name: '数据集 repo_id' })
  const root = page.getByRole('combobox', { name: '本地路径' })
  await expect(root).toHaveValue('')
  expect((await root.boundingBox())!.y).toBeGreaterThan((await repo.boundingBox())!.y)
  await repo.fill('local/custom')
  await root.fill('data/custom')
  await page.getByLabel(/训练比例/).fill('0.6')
  await expect.poll(() => calls.some(c => c.path === '/dataset/preview' && c.body.root === 'data/custom')).toBe(true)
  await page.getByLabel(/验证比例/).fill('0.2')
  await page.getByText('导入到模型训练').click()
  await expect(page.getByRole('heading', { name: '模型训练' })).toBeVisible()
  await expect(page.locator('.policy-select select')).toHaveValue('')
  await expect(page.getByRole('button', { name: '开始训练' })).toBeDisabled()
  await expect(page.getByLabel(/训练比例|验证比例/)).toHaveCount(0)
  await page.locator('.policy-select select').selectOption('bc')
  await expect(repo).toHaveValue('local/custom')
  await expect(root).toHaveValue('data/custom')
  await page.getByRole('button', { name: '校验配置' }).click()
  await expect.poll(() => calls.find(c => c.path === '/validate')?.body.overrides).toMatchObject({
    'dataset.repo_id': 'local/custom', 'dataset.train_fraction': .6, 'dataset.val_fraction': .2,
  })
  await repo.click()
  const remove = page.getByRole('button', { name: '删除数据集 repo_id历史项 local/custom' })
  page.once('dialog', dialog => dialog.accept())
  await remove.click()
  await expect(repo).toHaveValue('')
  await repo.click()
  await expect(page.getByRole('option', { name: 'local/custom' })).toHaveCount(0)
  expect(calls.some(c => c.path === '/dataset/delete')).toBe(false)
})

test('切换训练子页后保留草稿与调参栏宽度', async ({ page }) => {
  await mockTraining(page)
  await page.setViewportSize({ width: 1500, height: 950 })
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  await expect(page.getByRole('combobox', { name: '数据集 repo_id' })).toHaveValue('')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  const steps = page.getByLabel(/训练步数/)
  await steps.fill('1234')
  const positions = await page.locator('.train-layout :is([data-layout-id=parameters], [data-layout-id=tuning], [data-layout-id=config])').evaluateAll(ps => ps.map(p => p.getBoundingClientRect().left))
  expect(positions[0]).toBeLessThan(positions[1])
  expect(positions[1]).toBeLessThan(positions[2])
  const separator = page.getByRole('separator', { name: '调整调参与建议栏宽度' })
  const box = (await separator.boundingBox())!
  const tuning = page.locator('[data-layout-id="tuning"]')
  const before = (await tuning.boundingBox())!.width
  await page.mouse.move(box.x + 6, box.y + 35)
  await page.mouse.down()
  await page.mouse.move(box.x + 66, box.y + 35, { steps: 5 })
  await page.mouse.up()
  await expect.poll(async () => (await tuning.boundingBox())!.width).toBeGreaterThan(before + 50)
  await separator.press('ArrowLeft')
  const resized = (await tuning.boundingBox())!.width
  expect(resized).toBeCloseTo(before + 44, 0)
  await expect(page.getByRole('button', { name: '收起训练调参' })).toHaveCount(0)
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  await expect(separator).toHaveCount(0)
  await expect(page.locator('.sidebar')).not.toContainText('展开训练调参')
  await expect(steps).toBeHidden()
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  expect((await tuning.boundingBox())!.width).toBe(resized)
  await separator.dblclick()
  expect((await tuning.boundingBox())!.width).toBe(before)
  await expect(steps).toHaveValue('1234')
  await expect(page.locator('.command-text')).toHaveValue(/1234/)
})

test('紧凑命令框保留草稿，右上角复制使用编辑稿', async ({ page }) => {
  const calls = await mockTraining(page)
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  await page.getByRole('link', { name: '定位训练调参' }).click()
  const editor = page.getByRole('textbox', { name: '训练命令' })
  await expect(editor).toHaveValue(/50000/)
  const text = 'ilbench train policy=bc train.steps=22\n# 临时实验'
  await editor.fill(text)
  await page.getByLabel(/训练步数/).fill('4321')
  await page.getByRole('link', { name: '定位数据集与底模' }).click()
  await expect(editor).toBeHidden()
  await page.getByRole('combobox', { name: '数据集 repo_id' }).fill('local/demo')
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(editor).toHaveValue(text)
  const card = page.locator('[data-layout-id="command"]')
  await expect(card.locator('header, .command-actions')).toHaveCount(0)
  await expect(card.getByRole('button')).toHaveText(['恢复表单命令', '复制'])
  const copy = card.getByRole('button', { name: '复制', exact: true })
  const bounds = (await card.boundingBox())!
  const button = (await copy.boundingBox())!
  expect(bounds.x + bounds.width - button.x - button.width).toBeLessThanOrEqual(12)
  expect(button.y - bounds.y).toBeLessThanOrEqual(10)
  expect(bounds.width).toBeLessThanOrEqual(448)
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  for (const height of [650, 440]) {
    await card.evaluate((el, h) => { el.style.height = h + 'px' }, height)
    const panelBox = (await card.boundingBox())!
    const editorBox = (await editor.boundingBox())!
    expect(Math.abs(panelBox.y + panelBox.height - editorBox.y - editorBox.height)).toBeLessThan(2)
  }
  const reset = card.getByText('恢复表单命令')
  await expect(reset).toBeEnabled()
  await expect(editor).toHaveValue(text)
  await copy.click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(text)
  expect(calls.some(c => c.path === '/terminal' || c.path.startsWith('/gpu/'))).toBe(false)
  await reset.click()
  await expect(editor).toHaveValue(/4321/)
  await expect(card.getByRole('button')).toHaveText(['复制'])
})

test('切换训练数据集时只采用当前路径对应的划分', async ({ page }) => {
  await mockTraining(page)
  await page.route('**/api/dataset/available', r => r.fulfill({ json: {
    paths: ['data/old', 'data/new'],
    entries: { 'data/old': { revision: '1', settings: { train_fraction: 0.61, val_fraction: 0.19 } } },
  } }))
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('bc')
  const root = page.getByRole('combobox', { name: '本地路径' })
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  const command = page.getByRole('textbox', { name: '训练命令' })
  await root.click()
  await page.getByRole('option', { name: 'data/old' }).click()
  await expect(command).toHaveValue(/0\.61/)
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(root).toBeHidden()
  await page.getByRole('link', { name: '定位数据集与底模' }).click()
  await expect(root).toHaveValue('data/old')
  await root.click()
  await page.getByRole('option', { name: 'data/new' }).click()
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(command).toHaveValue(/data\/new/)
  await expect(command).not.toHaveValue(/0\.61|0\.19/)
})

test('SmolVLA 两卡分片支持一个样本，命令、校验和启动使用同一份配置', async ({ page }) => {
  const calls = await mockTraining(page)
  await page.route('**/api/launch', route => route.fulfill({ status: 409, json: { error: '模拟作业冲突' } }))
  await page.goto('/train')
  await page.locator('.policy-select select').selectOption('smolvla')
  await page.getByRole('combobox', { name: '数据集 repo_id' }).fill('local/demo')
  await page.getByLabel('底模路径', { exact: true }).fill(base)
  await page.getByRole('link', { name: '定位训练调参' }).click()
  await expect(page.getByText('smolvla 硬件估算')).toBeVisible()
  await page.getByRole('checkbox', { name: '模型分片' }).check()
  await expect(page.getByText('smolvla 硬件估算')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '应用建议' })).toHaveCount(0)
  await page.getByLabel(/Batch size/).fill('1')
  const command = page.getByRole('textbox', { name: '训练命令' })
  await expect(command).toHaveValue(/"train.model_sharding":true/)
  const preview = JSON.parse(await command.inputValue())
  expect(preview).toMatchObject({
    'train.model_sharding': true, 'train.gpu_count': 2, 'train.batch_size': 1, 'train.device': 'cuda',
  })
  await page.getByRole('button', { name: '校验配置' }).click()
  await expect.poll(() => calls.find(c => c.path === '/validate')?.body.overrides).toEqual(preview)
  const start = page.waitForRequest('**/api/launch')
  await page.getByRole('button', { name: '开始训练' }).click()
  expect((await start).postDataJSON()).toEqual({ action: 'train', policy: 'smolvla', overrides: preview })
})
