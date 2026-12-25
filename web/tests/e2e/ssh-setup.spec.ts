import { expect, test, type Page } from '@playwright/test'

const target = 'robot@192.168.1.20:2222'
const url = 'http://127.0.0.1:9321/predict'
const code = 'temporary-test-code'
const fingerprints = { fingerprint: 'SHA256:workstation', server_fingerprint: 'SHA256:gpu' }

async function setup(page: Page, running = false) {
  const calls: { path: string; data: unknown }[] = []
  let active = false
  let requested = false
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const action = path.split('/').at(-1)!
    if (request.method() === 'POST') calls.push({ path: action, data: request.postDataJSON() })
    const idle = { active: false, seconds: 0, fingerprint: '', server_fingerprint: '' }
    if (action === 'invite') active = true
    if (action === 'cancel' || action === 'approve') active = false
    const status = active ? { active, seconds: 175, ...fingerprints, fingerprint: requested ? fingerprints.fingerprint : '' } : idle
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {}, remote: { server: { port: 9245 } } },
      '/api/dataset/available': { paths: [] }, '/api/stream': { cameras: [], remote: {} },
      '/api/inference/connection': { running, role: running ? 'server' : null, url: '' },
      '/api/inference/connection/start': { running: true, role: 'host', url },
      '/api/inference/pairing/interfaces': { username: 'robot', addresses: ['192.168.1.20', '10.0.0.2'] },
      '/api/inference/pairing/status': status,
      '/api/inference/pairing/invite': { ...status, code },
      '/api/inference/pairing/approve': idle,
      '/api/inference/pairing/cancel': idle,
      '/api/inference/pairing/join': { target, ...fingerprints },
    }
    return route.fulfill({ json: data[path] ?? {} })
  })
  await page.goto('/inference')
  await page.getByLabel('定位远程推理').click()
  const panel = page.locator('.ssh-setup')
  if (running) await page.getByRole('button', { name: '服务器端', exact: true }).click()
  await panel.locator('summary').click()
  await expect(panel).not.toContainText(/ssh-setup\.sh|bash scripts|复制.*命令/)
  return { calls, panel, request: () => { requested = true } }
}

test('服务运行时生成配对码，重进后核对双方指纹并显式授权', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  const { calls, panel, request } = await setup(page, true)
  await expect(page.getByRole('button', { name: '停止策略服务' })).toBeVisible()
  await expect(panel.getByLabel('本机局域网 IP')).toHaveValue('192.168.1.20')
  const port = panel.getByLabel('SSH 登录端口')
  await expect(port).toHaveValue('22')
  await port.fill('2222')
  await panel.getByRole('button', { name: '生成配对码' }).click()
  await expect(panel.getByLabel('临时配对码')).toHaveValue(code)
  expect(calls).toContainEqual({ path: 'invite', data: { address: '192.168.1.20', ssh_port: 2222 } })
  await panel.getByText('复制配对码').click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(code)
  await expect(panel).toContainText('剩余 175 秒')
  await panel.locator('summary').click()
  await expect(panel.getByLabel('临时配对码')).toHaveCount(0)
  await panel.locator('summary').click()
  await expect(panel.getByLabel('临时配对码')).toHaveValue(code)
  request()
  await expect(panel).toContainText(fingerprints.fingerprint)
  await expect(panel).toContainText(fingerprints.server_fingerprint)
  await expect(panel.getByLabel('临时配对码')).toHaveCount(0)
  const approve = panel.getByRole('button', { name: '授权工作站', exact: true })
  await expect(approve).toBeDisabled()
  expect(calls.some(call => call.path === 'approve')).toBe(false)
  await panel.getByRole('checkbox').check()
  await approve.click()
  await expect(panel).toContainText('已授权')
  expect(calls.filter(c => c.path === 'approve')).toEqual([{ path: 'approve', data: { fingerprint: fingerprints.fingerprint } }])
})

test('取消邀请不授权，失败时保留重新配对入口', async ({ page }) => {
  const { calls, panel } = await setup(page, true)
  const invite = panel.getByRole('button', { name: '生成配对码' })
  await invite.click()
  await panel.getByRole('button', { name: '取消配对' }).click()
  await expect(panel).toContainText('已取消配对')
  await page.route('**/api/inference/pairing/invite', route => route.fulfill({ status: 400, json: { error: '网卡不可用' } }))
  await invite.click()
  await expect(panel.getByRole('alert')).toContainText('网卡不可用')
  await panel.getByText('刷新配对状态').click()
  await expect(invite).toBeEnabled()
  expect(calls).toContainEqual({ path: 'cancel', data: {} })
  expect(calls.some(call => call.path === 'approve')).toBe(false)
})

test('主机申请配对自动填入 SSH 目标，清除令牌，不自动打开隧道', async ({ page }) => {
  const { panel, calls } = await setup(page)
  const token = page.locator('input[type=password]')
  await token.fill('fake-only')
  const input = panel.getByLabel('服务器配对码')
  await input.fill(code)
  await panel.getByText('申请配对').click()
  await expect(panel).toContainText(fingerprints.fingerprint)
  await expect(panel).toContainText(fingerprints.server_fingerprint)
  await expect(page.getByLabel('SSH 目标', { exact: true })).toHaveValue(target)
  await expect(token).toHaveValue('')
  await expect(input).toHaveValue('')
  expect(calls).toContainEqual({ path: 'join', data: { code } })
  expect(calls.some(call => call.path === 'start')).toBe(false)
  await page.getByLabel('SSH 目标', { exact: true }).fill('manual@gpu')
  await expect(panel).not.toContainText(fingerprints.fingerprint)
})

test('手动连接保持端口校验，不在连接请求携带令牌或配对码', async ({ page }) => {
  const { calls } = await setup(page)
  const host = page.getByLabel('SSH 目标', { exact: true })
  const port = page.getByLabel('本地转发端口')
  const connect = page.getByRole('button', { name: '一键连接', exact: true })
  await page.getByText('如何获取 SSH 目标？').click()
  await expect(page.getByText('whoami', { exact: true })).toBeVisible()
  await expect(page.getByText('hostname -I', { exact: true })).toBeVisible()
  for (const ip of ['192.', '192.168.1', '192.168.1.256']) {
    await host.fill('robot@' + ip)
    await expect(connect).toBeDisabled()
    await expect(page.getByText(/请填完整的服务器 IPv4 地址/)).toBeVisible()
  }
  await host.fill('a@gpu;whoami')
  await expect(connect).toBeDisabled()
  await host.fill('robot@gpu:2222')
  await port.fill('65536')
  await expect(connect).toBeDisabled()
  await port.fill('9321')
  await page.locator('input[type=password]').fill('fake-only')
  await connect.click()
  await expect(page.getByRole('combobox', { name: '远端推理地址' })).toHaveValue(url)
  expect(calls.filter(c => c.path === 'start' || c.path === 'join')).toEqual([
    { path: 'start', data: { role: 'host', target: 'robot@gpu:2222', local_port: 9321 } },
  ])
})

test('服务器复制当前账号和所选网卡的 SSH 目标，不开启配对', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  const { panel, calls } = await setup(page, true)
  const copy = panel.getByRole('button', { name: '复制 SSH 目标' })
  await expect(panel.getByText('robot@192.168.1.20:22', { exact: true })).toBeVisible()
  await panel.getByLabel('本机局域网 IP').fill('10.0.0.2')
  await panel.getByLabel('SSH 登录端口').fill('2222')
  await copy.click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('robot@10.0.0.2:2222')
  await panel.getByLabel('本机局域网 IP').fill('192.')
  await expect(copy).toHaveCount(0)
  expect(calls.some(c => ['invite', 'approve', 'start'].includes(c.path))).toBe(false)
})

test('服务器无需展开配对即可显示和复制 Tailscale SSH 地址，刷新清除失效地址', async ({ page }) => {
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  const { panel, calls } = await setup(page)
  await expect(page.getByRole('button', { name: '显示 SSH 地址' })).toHaveCount(0)
  await page.getByRole('button', { name: '服务器端', exact: true }).click()
  let ip: string | null = '100.90.1.2'
  await page.route('**/api/inference/pairing/interfaces', route => route.fulfill({ json: {
    username: 'robot', addresses: ['192.168.1.20'], tailscale_ip: ip,
  } }))
  await page.getByRole('button', { name: '显示 SSH 地址' }).click()
  await expect(page.getByText('robot@100.90.1.2', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '复制地址', exact: true }).click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('robot@100.90.1.2')
  await expect(panel).not.toHaveAttribute('open', '')
  ip = null
  await page.getByRole('button', { name: '刷新 SSH 地址' }).click()
  await expect(page.getByText(/未检测到 Tailscale 网卡/)).toBeVisible()
  await expect(page.getByText('robot@100.90.1.2')).toHaveCount(0)
  expect(calls.some(c => ['invite', 'approve', 'start'].includes(c.path))).toBe(false)
})
