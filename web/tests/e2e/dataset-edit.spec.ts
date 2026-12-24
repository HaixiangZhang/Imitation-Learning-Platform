import { expect, test } from '@playwright/test'

const source = 'data/recordings/pick'
const output = 'data/recordings/pick_repaired'
const ready = {
  source, output, operation: 'repair', episode: null, episodes: 3, frames: 120, fps: 30,
  status: 'ready', issues: ['第 2 条轨迹疑似残留 4 帧'], revision: 'rev',
}

test.beforeEach(async ({ page }) => {
  const data: Record<string, unknown> = {
    '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
    '/api/policies': ['bc'], '/api/config': { dataset: {}, record: {}, camera: { devices: {} }, robot: { args: {} } },
    '/api/jobs': [], '/api/stream': { cameras: [], remote: {} },
    '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
    '/api/dataset/available': { paths: [source] },
    '/api/dataset/preview': { exists: false, path: source },
    '/api/dataset/scan': { exists: true, datasets: [{ path: output, name: 'pick_repaired' }] },
  }
  await page.route('**/api/**', r => r.fulfill({ json: data[new URL(r.request().url()).pathname] ?? {} }))
})

test('诊断与修复另存，切换工具保留路径且修改路径使预检失效', async ({ page }) => {
  let status = 'clean'
  await page.route('**/api/dataset/edit/check', r => r.fulfill({ json: {
    ...ready, status, issues: status === 'blocked' ? ['无法确认视频边界'] : status === 'clean' ? [] : ready.issues,
  } }))
  await page.route('**/api/dataset/edit', r => {
    expect(r.request().postDataJSON()).toEqual({ source, output: '', operation: 'repair', revision: 'rev', confirm: true })
    return r.fulfill({ json: ready })
  })
  await page.goto('/inspect')
  await page.getByRole('link', { name: '定位修复与删除轨迹', exact: true }).click()
  const field = page.getByRole('combobox', { name: '源数据集路径' })
  await field.click()
  await page.getByRole('option', { name: source, exact: true }).click()
  await page.getByRole('link', { name: '定位合并数据集' }).press('Enter')
  await expect(field).toBeHidden()
  await page.getByRole('link', { name: '定位修复与删除轨迹' }).press('Enter')
  await expect(field).toHaveValue(source)
  const check = page.getByRole('button', { name: '检查是否可修复' })
  const save = page.getByRole('button', { name: '修复并另存' })
  await check.click()
  await expect(page.getByText('未发现需要修复的重录尾帧')).toBeVisible()
  await expect(save).toBeDisabled()
  status = 'blocked'
  await check.click()
  await expect(page.getByText('无法确认视频边界')).toBeVisible()
  await expect(save).toBeDisabled()
  status = 'ready'
  await check.click()
  await expect(page.getByText(ready.issues[0])).toBeVisible()
  await expect(save).toBeEnabled()
  const target = page.getByLabel('另存名称或路径（可选）')
  await target.fill('copy')
  await expect(save).toBeDisabled()
  await target.clear()
  await check.click()
  await save.click()
  await expect(page.getByText('已另存为新数据集', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: '定位数据集来源', exact: true }).click()
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue(output)
  await expect(page.locator('.scan-row')).toContainText(output)
})

test('删除按 1 起始序号预检，取消不执行，确认只另存副本', async ({ page }) => {
  const report = { ...ready, operation: 'delete', output: 'data/recordings/new', episodes: 2, episode: 2, issues: [] }
  let writes = 0
  await page.route('**/api/dataset/edit/check', r => r.fulfill({ json: report }))
  await page.route('**/api/dataset/edit', r => {
    writes++
    expect(r.request().postDataJSON()).toEqual({
      source, operation: 'delete', episode: 2, output: 'new', confirm: true, revision: 'rev',
    })
    return r.fulfill({ json: report })
  })
  await page.goto('/inspect')
  await page.getByRole('link', { name: '定位修复与删除轨迹', exact: true }).click()
  await page.getByLabel('源数据集路径', { exact: true }).fill(source)
  await page.getByLabel('轨迹操作').selectOption('delete')
  await page.getByLabel('另存名称或路径（可选）').fill('new')
  const number = page.getByLabel('轨迹序号（从 1 开始）')
  const check = page.getByRole('button', { name: '检查删除影响' })
  const button = page.getByRole('button', { name: '删除第 2 条轨迹并另存' })
  for (const n of ['0', '1.5']) {
    await number.fill(n)
    await expect(check).toBeDisabled()
  }
  await number.fill('2')
  await check.click()
  await expect(button).toBeVisible()
  await number.fill('3')
  await expect(button).toHaveCount(0)
  await number.fill('2')
  await check.click()
  let prompt = ''
  page.once('dialog', async dialog => {
    prompt = dialog.message()
    await dialog.dismiss()
  })
  await button.click()
  expect(prompt).toContain('仅在副本中删除第 2 条轨迹')
  expect(prompt).toContain(report.output)
  expect(writes).toBe(0)
  page.once('dialog', d => d.accept())
  await button.click()
  await page.getByRole('link', { name: '定位数据集来源', exact: true }).click()
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue(report.output)
  expect(writes).toBe(1)
})
