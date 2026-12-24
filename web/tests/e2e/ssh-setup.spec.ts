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
      '/api/inference/pairing/interfaces': { addresses: ['192.168.1.20'] },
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
  await panel.getByText('生成配对码').click()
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
  const invite = panel.getByText('生成配对码')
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
