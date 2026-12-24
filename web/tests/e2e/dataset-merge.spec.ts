import { expect, test } from '@playwright/test'

const draft = { first: 'data/recordings/a', second: 'data/recordings/b', output: 'combined' }
const report = { ...draft, output: 'data/recordings/combined', episodes: 8, frames: 1450, fps: 30, revision: 'rev' }

test.beforeEach(async ({ page }) => {
  const data: Record<string, unknown> = {
    '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
    '/api/policies': ['bc'], '/api/config': { dataset: {}, record: {}, camera: { devices: {} }, robot: { args: {} } },
    '/api/jobs': [], '/api/stream': { cameras: [], remote: {} },
    '/api/record/settings': { values: {}, history: { instructions: [], dataset_names: [] } },
    '/api/dataset/available': { paths: [] },
    '/api/dataset/preview': { exists: false, path: report.output },
  }
  await page.route('**/api/**', route => route.fulfill({ json: data[new URL(route.request().url()).pathname] ?? {} }))
})

test('扫描选择与手填路径，检查后合并一次并选中新数据集', async ({ page }) => {
  let submitted = 0
  let done!: () => void
  const wait = new Promise<void>(resolve => { done = resolve })
  await page.route('**/api/dataset/scan', r => r.fulfill({ json: {
    exists: true, datasets: submitted ? [{ path: report.output, name: draft.output }] : [{ path: draft.first, name: 'a' }],
  } }))
  await page.route('**/api/dataset/merge/check', r => {
    expect(r.request().postDataJSON()).toEqual(draft)
    return r.fulfill({ json: report })
  })
  await page.route('**/api/dataset/merge', async r => {
    submitted++
    expect(r.request().postDataJSON()).toEqual({ ...draft, confirm: true, revision: report.revision })
    await wait
    await r.fulfill({ json: report })
  })
  await page.goto('/inspect')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await page.getByRole('button', { name: '扫描 data 目录' }).click()
  const first = page.getByRole('combobox', { name: '数据集 A 路径' })
  await first.click()
  await page.getByRole('option', { name: draft.first }).click()
  const second = page.getByRole('combobox', { name: '数据集 B 路径' })
  await second.fill(draft.first)
  await page.getByLabel('输出名称或路径').fill(draft.output)
  const check = page.getByRole('button', { name: '检查可行性' })
  const merge = page.getByRole('button', { name: '合并并另存' })
  await expect(check).toBeDisabled()
  await second.fill(draft.second)
  await page.getByRole('button', { name: '展开子侧边栏' }).press('Enter')
  await expect(first).toBeHidden()
  await page.getByRole('link', { name: '定位合并数据集' }).press('Enter')
  await expect(first).toBeVisible()
  await page.getByRole('button', { name: '收起子侧边栏' }).press('Enter')
  await expect(first).toHaveValue(draft.first)
  await expect(merge).toBeDisabled()
  await check.click()
  await expect(page.getByText(/检查通过 · 8 条轨迹 · 1450 帧/)).toBeVisible()
  await merge.click()
  await expect(page.getByRole('button', { name: '合并中…' })).toBeDisabled()
  await expect(first).toBeDisabled()
  done()
  await expect(page.getByText('合并完成，已另存为新数据集')).toBeVisible()
  await expect(page.getByRole('combobox', { name: '本地路径' })).toHaveValue(report.output)
  await expect(page.locator('.scan-row')).toContainText(report.output)
  expect(submitted).toBe(1)
})

test('修改输出使在途和已通过的检查失效，合并冲突后必须重检', async ({ page }) => {
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/dataset/merge/check', async r => {
    await wait
    await r.fulfill({ json: report })
  })
  await page.route('**/api/dataset/merge', r => r.fulfill({ status: 409, json: { error: '源数据已更新，请重新检查' } }))
  await page.goto('/inspect')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  await page.getByLabel('数据集 A 路径', { exact: true }).fill(draft.first)
  await page.getByLabel('数据集 B 路径', { exact: true }).fill(draft.second)
  const output = page.getByLabel('输出名称或路径')
  await output.fill('original')
  const check = page.getByRole('button', { name: '检查可行性' })
  const merge = page.getByRole('button', { name: '合并并另存' })
  await check.click()
  await output.fill(draft.output)
  release()
  await expect(check).toBeEnabled()
  await expect(merge).toBeDisabled()
  await check.click()
  await expect(merge).toBeEnabled()
  await output.fill('changed')
  await expect(merge).toBeDisabled()
  await output.fill(draft.output)
  await check.click()
  await merge.click()
  await expect(page.getByText('源数据已更新，请重新检查')).toBeVisible()
  await expect(merge).toBeDisabled()
  await expect(check).toBeEnabled()
})
