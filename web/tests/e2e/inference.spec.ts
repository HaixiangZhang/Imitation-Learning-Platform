import { expect, test, type Page } from '@playwright/test'

async function mockInference(page: Page, available: object, collapse = true) {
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
        remote: { server: { port: 9500 }, async_enabled: false, chunk_size: 16, control_hz: 30 },
      },
      '/api/jobs': [],
      '/api/dataset/available': available,
      '/api/stream': { enabled: true, cameras: [], remote: {} },
    }
    return route.fulfill({ json: data[url.pathname] ?? {} })
  })
  await page.goto('/inference')
  if (collapse) await page.getByRole('button', { name: '收起子侧边栏' }).click()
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
  await expect(checkpoint).toBeVisible()
  await expect(page.getByRole('button', { name: '测试相机' })).toHaveCount(0)
  await expect(page.locator('[data-layout-id="stream"]')).toHaveCount(0)
  await page.getByLabel(/接入从臂和相机/).check()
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

test('两端连接分别启停，切换角色卸载相机并撤销真机授权', async ({ page }) => {
  const writes = await mockInference(page, { paths: [] })
  const url = 'http://127.0.0.1:9600/predict'
  const checkpoint = 'outputs/train/bc_run/checkpoints/001000/bc.pt'
  const calls: unknown[] = []
  let role: string | null = null
  await page.route('**/api/inference/connection**', route => {
    const request = route.request()
    if (request.method() === 'POST') {
      const body = request.postDataJSON()
      calls.push(body)
      role = request.url().endsWith('/start') ? body.role : null
    }
    return route.fulfill({ json: { running: Boolean(role), role, url } })
  })
  await page.route('**/api/models/checkpoints?*', route => route.fulfill({
    json: { policy: 'bc', candidates: [{ status: 'ok', path: checkpoint }] },
  }))
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  await click('远程推理')
  await expect(page.getByRole('button', { name: '测试相机' })).toBeVisible()
  await page.getByLabel('SSH 目标').fill('user@gpu')
  await click('一键连接')
  await expect(page.getByRole('combobox', { name: '远端推理地址' })).toHaveValue(url)
  await click('断开隧道')
  await expect(page.getByLabel('SSH 目标')).toBeVisible()
  await page.getByLabel('真机推理（把动作下发给从臂）').check()
  await page.getByLabel('我确认现场安全，允许驱动真实机械臂').check()
  await click('服务器端')
  await expect(page.locator('[data-layout-id="stream"]')).toHaveCount(0)
  await expect(page.getByText('真机推理（把动作下发给从臂）')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '一键启动服务' })).toBeDisabled()
  await page.locator('.policy-select select').selectOption('bc')
  await click('扫描权重')
  await page.getByRole('combobox', { name: 'Checkpoint 路径' }).click()
  await page.getByRole('option', { name: checkpoint }).click()
  await page.getByLabel(/设备/).selectOption('cpu')
  await page.getByLabel('服务令牌').fill('server-only')
  await click('一键启动服务')
  await click('停止策略服务')
  await expect(page.getByLabel('服务令牌')).toHaveValue('')
  await click('主机端')
  await expect(page.getByLabel('真机推理（把动作下发给从臂）')).not.toBeChecked()
  await expect(page.locator('input[type=password]')).toHaveValue('')
  expect(calls).toEqual([
    { role: 'host', target: 'user@gpu' }, { role: 'host' },
    { role: 'server', policy: 'bc', checkpoint, token: 'server-only', device: 'cpu' }, { role: 'server' },
  ])
  expect(writes).toEqual([])
})

test('隧道启动失败保留手工地址并允许重试', async ({ page }) => {
  await mockInference(page, { paths: [] })
  await page.route('**/api/inference/connection/start', route =>
    route.fulfill({ status: 400, json: { error: 'SSH 目标不可达' } }))
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  const address = page.getByRole('combobox', { name: '远端推理地址' })
  await address.fill('https://example.invalid/predict')
  await page.getByLabel('SSH 目标').fill('user@gpu')
  const connect = page.getByRole('button', { name: '一键连接' })
  await connect.click()
  await expect(page.getByText('SSH 目标不可达')).toBeVisible()
  await expect(address).toHaveValue('https://example.invalid/predict')
  await expect(connect).toBeEnabled()
})

test('远程推理按角色显示可折叠的字段说明，切换说明保留输入', async ({ page }) => {
  const writes = await mockInference(page, { paths: [] })
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  const ssh = page.getByLabel('SSH 目标')
  await ssh.fill('user@gpu')
  const help = page.locator('.field-help')
  await expect(help).toHaveCount(4)
  await expect(page.locator('.field-help[open]')).toHaveCount(0)
  for (const item of await help.all()) {
    await item.locator('summary').click()
    await expect(item.locator('div')).toBeVisible()
    await item.locator('summary').click()
    await expect(item.locator('div')).toBeHidden()
  }
  await expect(ssh).toHaveValue('user@gpu')
  await page.getByText('如何获取远端推理地址？').click()
  await expect(help.filter({ hasText: '远端推理地址' })).toContainText('127.0.0.1:9500/predict')
  await expect(page.getByRole('heading', { name: '远程推理使用说明' })).toBeVisible()
  await page.getByRole('button', { name: '服务器端', exact: true }).click()
  await expect(help).toHaveCount(3)
  await expect(page.locator('.field-help[open]')).toHaveCount(0)
  await page.getByText('如何生成服务令牌？').click()
  await expect(help.filter({ hasText: '浏览器会在本机生成随机令牌' })).toBeVisible()
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  await page.getByRole('button', { name: '生成令牌', exact: true }).click()
  const token = page.getByLabel('服务令牌')
  await expect(token).toHaveValue(/^[a-f0-9]{64}$/)
  await page.getByRole('button', { name: '复制令牌', exact: true }).click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(await token.inputValue())
  await page.getByText('如何选择策略和权重路径？').click()
  await expect(help.filter({ hasText: '策略和权重路径' })).toContainText('outputs/train/')
  expect(writes).toEqual([])
})

test('推理扫描保留 last 和数字步数，可选择 last 目录', async ({ page }) => {
  await mockInference(page, { paths: [] })
  const paths = ['001000', 'last'].map(step => `outputs/train/act_run/checkpoints/${step}/pretrained_model`)
  await page.route('**/api/models/checkpoints?*', route => {
    expect(new URL(route.request().url()).searchParams.get('inference')).toBe('true')
    return route.fulfill({ json: { policy: 'act', candidates: paths.map(path => ({ status: 'ok', path })) } })
  })
  await page.locator('.policy-select select').selectOption('act')
  await page.getByRole('button', { name: '扫描权重' }).click()
  const field = page.getByRole('combobox', { name: 'Checkpoint 路径' })
  await field.click()
  await expect(page.getByRole('option', { name: paths[0] })).toBeVisible()
  await page.getByRole('option', { name: paths[1] }).click()
  await expect(field).toHaveValue(paths[1])
})

test('连接服务器复用 SSH 输入，连接中禁止通过子栏或页头切换模式', async ({ page }) => {
  await mockInference(page, { paths: [] }, false)
  const local = page.getByRole('link', { name: '定位本地推理' })
  const remote = page.getByRole('link', { name: '定位远程推理' })
  const connect = page.getByRole('link', { name: '定位连接服务器' })
  await expect(local).toHaveAttribute('aria-current', 'location')
  await remote.press('Enter')
  const ssh = page.getByLabel('SSH 目标', { exact: true })
  await ssh.fill('user@gpu')
  await connect.click()
  await expect(ssh).toHaveValue('user@gpu')
  await expect(page.getByRole('combobox', { name: '远端推理地址' })).toBeHidden()
  await expect(page.getByRole('button', { name: '保存地址' })).toBeHidden()
  await page.getByText('2 · 从工作站连接').click()
  await expect(page.locator('[data-layout-id=remote]')).toContainText('等待服务器授权后点击「一键连接」')
  await expect(page.locator('[data-layout-id=remote]')).toContainText('127.0.0.1:9500/predict')
  await ssh.fill('user@other')
  await remote.click()
  await expect(ssh).toHaveValue('user@other')
  await connect.click()

  let release!: () => void
  const blocked = new Promise<void>(resolve => { release = resolve })
  const url = 'http://127.0.0.1:9600/predict'
  await page.route('**/api/inference/connection/start', async route => {
    await blocked
    await route.fulfill({ json: { running: true, role: 'host', url } })
  })
  try {
    await page.getByRole('button', { name: '一键连接', exact: true }).click()
    await expect(local).toHaveAttribute('aria-disabled', 'true')
    await local.press('Enter')
    await expect(connect).toHaveAttribute('aria-current', 'location')
    await expect(ssh).toBeVisible()
    await page.getByRole('button', { name: '收起子侧边栏' }).click()
    await expect(page.getByRole('button', { name: '本地推理', exact: true })).toBeDisabled()
  } finally {
    release()
  }
  await expect(page.getByRole('combobox', { name: '远端推理地址' })).toHaveValue(url)
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  await expect(local).toBeEnabled()
})

test('子栏切换推理模式会撤销真机授权并清除令牌，保留远端地址', async ({ page }) => {
  await mockInference(page, { paths: [] }, false)
  const remote = page.getByRole('link', { name: '定位远程推理' })
  await remote.click()
  const address = page.getByRole('combobox', { name: '远端推理地址' })
  const token = page.locator('input[type=password]')
  await address.fill('https://example.invalid/predict')
  await token.fill('fake')
  const safety = page.getByLabel('我确认现场安全，允许驱动真实机械臂')
  const execute = page.getByLabel('真机推理（把动作下发给从臂）')
  await page.getByLabel('定位推理确认').click()
  await execute.check()
  await safety.check()
  await page.getByLabel('定位本地推理').click()
  await expect(page.getByLabel(/接入从臂和相机/)).toBeVisible()
  await remote.click()
  await expect(address).toHaveValue('https://example.invalid/predict')
  await expect(token).toHaveValue('')
  await page.getByLabel('定位推理确认').click()
  await expect(execute).not.toBeChecked()
  await expect(safety).toHaveCount(0)
  await expect(page.getByRole('button', { name: '开始远程推理（只读）' })).toBeVisible()
})

test('服务器端从历史和粘贴的续训配置自动定位推理目录，配对接口缺失提示重启', async ({ page }) => {
  const directory = 'outputs/train/model/checkpoints/021336/pretrained_model'
  await mockInference(page, { paths: [], inference: { checkpoints: { act: directory + '/train_config.json' } } })
  await page.route('**/api/inference/pairing/status', route => route.fulfill({ status: 405, json: { error: 'Method Not Allowed' } }))
  await page.locator('.policy-select select').selectOption('act')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('button', { name: '服务器端', exact: true }).click()
  const field = page.getByRole('combobox', { name: 'Checkpoint 路径' })
  await expect(field).toHaveValue(directory)
  await field.fill('other/pretrained_model/train_config.json')
  await expect(field).toHaveValue('other/pretrained_model')
  const setup = page.locator('.ssh-setup')
  await setup.locator('summary').click()
  await expect(setup.getByRole('alert')).toContainText('HTTP 405')
  await expect(setup.getByRole('alert')).toContainText('重启后端')
  await expect(setup).not.toContainText('未能列出网卡')
})

test('服务器扫描后直接显示 last 的数字步数回退，选择只填入有效路径', async ({ page }) => {
  const root = 'outputs/train/act_run/checkpoints/'
  const path = root + '021336/pretrained_model'
  await mockInference(page, { paths: [], inference: { checkpoints: { act: root + 'last/pretrained_model' } } })
  await page.route('**/api/models/checkpoints?*', route => route.fulfill({ json: {
    policy: 'act', candidates: [{ path, status: 'ok', latest: 'last 不可用 · 最新可用步数 021336' }],
  } }))
  await page.locator('.policy-select select').selectOption('act')
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('button', { name: '服务器端', exact: true }).click()
  await page.getByRole('button', { name: '扫描权重' }).click()
  const fallback = page.getByRole('option', { name: /last 不可用/ })
  await expect(fallback).toBeVisible()
  await expect(page.getByRole('option', { name: /checkpoints\/last\// })).toHaveCount(0)
  await fallback.click()
  await expect(page.getByRole('combobox', { name: 'Checkpoint 路径' })).toHaveValue(path)
})

test('两端仅在就绪后提示成功，断开或进程退出撤销状态', async ({ page }) => {
  await mockInference(page, { paths: [] })
  let role: string | null = null
  let ready = false
  let error = ''
  await page.route('**/api/inference/connection**', route => {
    const req = route.request()
    if (req.method() === 'POST') {
      role = req.url().endsWith('/start') ? req.postDataJSON().role : null
      ready = false
    }
    return route.fulfill({ json: { running: !!role, ready, role, error, url: 'http://127.0.0.1:9500/predict' } })
  })
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  await click('远程推理')
  await page.getByLabel('SSH 目标').fill('user@gpu')
  const box = page.locator('.connection-controls')
  await click('一键连接')
  await expect(box).toContainText('正在建立 SSH 隧道')
  await expect(box).not.toContainText('连接成功')
  ready = true
  await expect(box.locator('.ready')).toContainText('SSH 隧道连接成功')
  await click('刷新状态')
  await expect(page.locator('.toast').filter({ hasText: 'SSH 隧道连接成功' })).toHaveCount(1)
  await click('断开隧道')
  await expect(box.locator('.ready')).toHaveCount(0)
  await click('服务器端')
  await page.locator('.policy-select select').selectOption('bc')
  await page.getByRole('combobox', { name: 'Checkpoint 路径' }).fill('models/bc.pt')
  await page.getByLabel(/设备/).selectOption('cpu')
  await page.getByLabel('服务令牌').fill('fake')
  await click('一键启动服务')
  await expect(box).toContainText('正在加载模型')
  await expect(box).not.toContainText('启动成功')
  ready = true
  await click('刷新状态')
  await expect(box.locator('.ready')).toContainText('策略服务启动成功')
  await expect(page.locator('.toast').filter({ hasText: '策略服务启动成功' })).toHaveCount(1)
  role = null
  ready = false
  error = '进程已退出'
  await click('刷新状态')
  await expect(box.getByRole('alert')).toContainText(error)
  await expect(box.locator('.ready')).toHaveCount(0)
})

test('401 区分缺失与被拒的令牌，允许返回填写并重新验证', async ({ page }) => {
  await mockInference(page, { paths: [] }, false)
  await page.route('**/api/inference/remote/ping', route => {
    const ok = route.request().postDataJSON().token === 'current-test-token'
    return route.fulfill({ json: { ok, status: ok ? 200 : 401, latency_ms: 10, message: '' } })
  })
  await page.getByLabel('定位远程推理').click()
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('http://127.0.0.1:9500/predict')
  const confirm = page.getByLabel('定位推理确认')
  const ping = page.getByRole('button', { name: '测试连接' })
  const token = page.locator('input[type=password]')
  await confirm.click()
  await ping.click()
  await expect(page.getByText(/401 · 主机端未填写/)).toBeVisible()
  for (const value of ['wrong', 'current-test-token']) {
    await expect(page.getByRole('button', { name: /开始远程推理/ })).toBeDisabled()
    await page.getByRole('button', { name: '填写访问令牌' }).click()
    await expect(token).toBeFocused()
    await token.fill(value)
    await confirm.click()
    await ping.click()
    if (value === 'wrong') await expect(page.getByText(/401 · 服务拒绝/)).toBeVisible()
  }
  await expect(page.getByText(/状态 200/)).toBeVisible()
  await expect(page.getByRole('button', { name: /开始远程推理/ })).toBeEnabled()
})

test('低带宽预览只供单帧和只读任务，不能与真机执行同时开启', async ({ page }) => {
  await mockInference(page, { paths: [] })
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('http://127.0.0.1:9500/predict')
  const preview = page.getByLabel(/低带宽预览/)
  const motion = page.getByLabel(/真机推理（把动作下发给从臂）/)
  await preview.check()
  await expect(motion).toBeDisabled()
  page.once('dialog', dialog => dialog.accept())
  const capture = page.waitForRequest('**/api/inference/remote/predict')
  await page.getByRole('button', { name: '单帧预测' }).click()
  expect((await capture).postDataJSON()).toMatchObject({ capture: true, preview_low_bandwidth: true })
  await preview.uncheck()
  await motion.check()
  await expect(preview).toBeDisabled()
  await motion.uncheck()
  await preview.check()
  const launch = page.waitForRequest('**/api/launch')
  await page.getByRole('button', { name: '开始远程推理（只读）' }).click()
  expect((await launch).postDataJSON()).toMatchObject({
    execute_remote: false, overrides: { 'remote.preview_low_bandwidth': true },
  })
})

test('异步动作序列沿用配置，校验控制参数并在更改后撤销真机授权', async ({ page }) => {
  await mockInference(page, { paths: [] })
  await page.getByRole('button', { name: '远程推理', exact: true }).click()
  await page.getByRole('combobox', { name: '远端推理地址' }).fill('http://127.0.0.1:9500/predict')
  const sequence = page.getByLabel('异步动作序列与主机本地控制')
  const size = page.getByLabel('每组动作数')
  const hz = page.getByLabel('主机控制频率（Hz）')
  const launch = page.getByRole('button', { name: /开始远程推理/ })
  await expect(sequence).not.toBeChecked()
  await expect(size).toHaveCount(0)
  await sequence.check()
  await expect(size).toHaveValue('16')
  await expect(hz).toHaveValue('30')
  await size.fill('1')
  await expect(page.getByText(/每组动作数须为/)).toBeVisible()
  await expect(launch).toBeDisabled()
  await size.fill('50')
  for (const invalid of ['0', '51', '0.5']) {
    await hz.fill(invalid)
    await expect(launch).toBeDisabled()
  }
  await hz.fill('20')
  const motion = page.getByLabel('真机推理（把动作下发给从臂）')
  const confirm = page.getByLabel('我确认现场安全，允许驱动真实机械臂')
  await motion.check()
  await confirm.check()
  await expect(launch).toBeEnabled()
  await size.fill('12')
  await expect(confirm).not.toBeChecked()
  await expect(launch).toBeDisabled()
  await motion.uncheck()
  const submitted = page.waitForRequest('**/api/launch')
  await launch.click()
  expect((await submitted).postDataJSON()).toMatchObject({
    execute_remote: false, confirm: false,
    overrides: { 'remote.async_enabled': true, 'remote.chunk_size': 12, 'remote.control_hz': 20 },
  })
})
