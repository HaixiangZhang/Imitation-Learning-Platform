import { expect, test } from '@playwright/test'

test('SSH 配置按角色生成命令，校验端口并隔离服务令牌', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'])
  const writes: unknown[] = []
  const url = 'http://127.0.0.1:9321/predict'
  await page.route('**/api/**', route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'POST' && path.startsWith('/api/inference/connection')) writes.push(request.postDataJSON())
    const data: Record<string, unknown> = {
      '/api/layout': { width: 205, collapsed: false, pages: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/config': { dataset: {}, remote: { server: { port: 9245 } } },
      '/api/dataset/available': { paths: [] }, '/api/stream': { cameras: [], remote: {} },
      '/api/inference/connection': { running: false, role: null, url: '' },
      '/api/inference/connection/start': { running: true, role: 'host', url },
    }
    return route.fulfill({ json: data[path] ?? {} })
  })
  await page.goto('/inference')
  await page.getByLabel('定位远程推理').click()
  await expect(page.getByRole('group', { name: '本机角色' })).toBeInViewport()
  await page.getByRole('button', { name: '服务器端' }).click()
  const setup = page.locator('.ssh-setup')
  await setup.locator('summary').click()
  await expect(setup.locator('code')).toHaveText('bash scripts/ssh-setup.sh server')
  await page.getByRole('button', { name: '主机端' }).click()
  await setup.locator('summary').click()
  const target = page.getByLabel('SSH 目标', { exact: true })
  const port = page.getByLabel('本地转发端口')
  const connect = page.getByRole('button', { name: '一键连接' })
  await target.fill('a@gpu;whoami')
  await expect(connect).toBeDisabled()
  await expect(setup.locator('code')).toHaveCount(0)
  await target.fill('robot@gpu:2222')
  await port.fill('65536')
  await expect(connect).toBeDisabled()
  await port.fill('9321')
  await page.locator('input[type=password]').fill('fake-only')
  await expect(setup.locator('code')).toHaveText(['host', 'verify'].map(role =>
    'bash scripts/ssh-setup.sh ' + role + ' -t robot@gpu:2222 -L 9321:9245'))
  await setup.getByRole('button', { name: '复制验证隧道命令' }).click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(
    'bash scripts/ssh-setup.sh verify -t robot@gpu:2222 -L 9321:9245')
  expect(writes).toEqual([])
  await connect.click()
  await expect(page.getByRole('combobox', { name: '远端推理地址' })).toHaveValue(url)
  expect(writes).toEqual([{ role: 'host', target: 'robot@gpu:2222', local_port: 9321 }])
})
