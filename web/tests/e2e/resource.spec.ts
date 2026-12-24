import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
      '/api/health': { ok: true },
      '/api/policies': ['bc'],
      '/api/config': { record: {}, dataset: {}, task: {}, teleop: {}, camera: { devices: {} } },
      '/api/record/settings': { revision: 'a', values: {}, history: {} },
      '/api/jobs': url.search ? { items: [], total: 0, limit: 20, offset: 0 } : [],
    }
    return route.fulfill({ json: data[url.pathname] ?? {} })
  })
})

test('慢速编辑器不阻塞参数树，下载结束后定位已选择的行', async ({ page }) => {
  let release!: () => void
  const blocked = new Promise<void>(resolve => { release = resolve })
  await page.route('**/assets/YamlEditor-*.js', async route => {
    await blocked
    await route.continue()
  })
  const file = 'config.yaml'
  await page.route('**/api/config/workspace?*', route => route.fulfill({ json: {
    policy: 'bc', policies: ['bc'],
    files: [{ path: file, name: file, hash: 'demo', content: '# seed\nseed: 42\n' }],
    params: [{
      path: 'seed', local_path: 'seed', file, line: 2, column: 1, value: 42, kind: 'number',
      tag: 'tune', editable: true, protected: false, shared: false, used_by: ['bc'],
    }],
  } }))
  await page.goto('/config', { waitUntil: 'domcontentloaded' })
  try {
    await expect(page.locator('.policy-pick select')).toHaveValue('bc')
    await page.locator('.tree-key[title="seed"]').click()
    await expect(page.getByText('正在加载 YAML 编辑器…')).toBeVisible()
  } finally {
    release()
  }
  await expect(page.locator('.cm-content')).toBeFocused()
  await expect(page.locator('.status-cursor')).toContainText('行 2')
  await page.keyboard.type('seed: 7')
  await expect(page.locator('.cm-content')).toContainText('seed: 7')
  await expect(page.locator('.status-dirty')).toBeVisible()
})

test('预览关闭时降低探测频率，隐藏时暂停，重新可见时读取新状态', async ({ page }) => {
  let count = 0
  await page.clock.install()
  await page.route('**/api/stream', route => route.fulfill({ json: {
    enabled: true, remote: {}, cameras: [{ name: 'front', frames: ++count }],
  } }))
  await page.goto('/record')
  await page.getByRole('link', { name: '定位相机画面', exact: true }).click()
  const stream = page.locator('.stream-footer')
  await expect(stream).toContainText('1 帧')
  await page.getByLabel('定位开始采集').click()
  await expect(page.locator('.stream')).toHaveCount(1)
  await expect(stream).toBeVisible()
  expect(count).toBe(1)
  await page.clock.fastForward(8000)
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.clock.fastForward(30000)
  await page.evaluate(() => {
    Reflect.deleteProperty(document, 'hidden')
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect(stream).toContainText('2 帧')
  expect(count).toBe(2)
})

test('断流后替换快照并从新文件字节数续读', async ({ page }) => {
  const offsets: string[] = []
  let snapshots = 0
  await page.route('**/api/detail?id=run', route => route.fulfill({ json: {
    job: { id: 'run', action: 'train', policy: 'bc', status: 'running', created: 1, command: [], output: 'run' },
    log: ++snapshots === 1 ? '旧日志' : '新日志', log_size: 70000 + snapshots, metrics: [], artifacts: [],
  } }))
  await page.route('**/api/jobs/run/logs?*', route => {
    offsets.push(new URL(route.request().url()).search)
    if (offsets.length === 1) return route.abort()
    return route.fulfill({ contentType: 'text/event-stream', body: 'data: {"chunk":"已续读"}\n\n' })
  })
  await page.goto('/jobs?id=run')
  await expect(page.locator('.log-panel pre')).toHaveText('新日志已续读', { timeout: 12000 })
  expect(offsets).toEqual(['?offset=70001', '?offset=70002'])
})

test('配置中心默认折叠全部分组，搜索展开并可直接定位其他策略', async ({ page }) => {
  await page.route('**/api/config/workspace?*', route => {
    const policy = new URL(route.request().url()).searchParams.get('policy') || 'bc'
    const file = 'configs/policy/' + policy + '.yaml'
    return route.fulfill({ json: {
      policy, policies: ['bc', 'act'], policy_variants: { 'policy.name': { bc: 'bc', act: 'act' } },
      files: [{ path: file, name: file, hash: 'demo', content: 'name: ' + policy }],
      params: [{ path: 'policy.name', local_path: 'name', file, line: 1, value: policy,
        kind: 'string', editable: true, used_by: [policy] }],
    } })
  })
  await page.goto('/config')
  await expect(page.getByRole('button', { name: '展开全部节点' })).toBeVisible()
  const field = page.locator('.tree-key[title="policy.name"]')
  await expect(field).toBeHidden()
  const search = page.getByPlaceholder('搜索参数路径、文件名或值')
  await search.fill('name')
  await expect(field).toBeVisible()
  await search.clear()
  await expect(field).toBeHidden()
  await page.getByText('策略差异 · 1', { exact: true }).click()
  await page.getByText('policy · 1', { exact: true }).click()
  await page.getByRole('button', { name: 'act · act' }).click()
  await expect(page.locator('.policy-pick select')).toHaveValue('act')
  await expect(field).toBeVisible()
})
