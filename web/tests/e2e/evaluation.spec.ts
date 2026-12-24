import { expect, test, type Page } from '@playwright/test'

async function mockEvaluation(page: Page, ids: string[]) {
  const jobs = ids.map(id => ({ id, job_id: id, folder: null, status: 'completed', policy: 'bc' }))
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 205, collapsed: false, pages: {} },
      '/api/config': {}, '/api/policies': ['bc'], '/api/jobs': [],
      '/api/training-runs': jobs,
      '/api/jobs/bc1': { metrics: [
        { step: 1000, val_mse: 0.03 }, { step: 3000, val_mse: 0.02 },
        { step: 4000, val_mse: 0.01 }, { step: 5000, val_mse: null },
      ] },
      '/api/jobs/native': { metrics: [
        { loss: 0.23, source: 'log' }, { eval_loss: 0.08, step: 2000, source: 'log' },
        { loss: 0.13, source: 'log' },
      ] },
      '/api/jobs/empty': { metrics: [{ step: 100 }] },
    }
    return route.fulfill({ json: data[url.pathname + url.search] ?? {} })
  })
}

test('训练结果按真实步数定位，日志损失使用采样序号，切换后保留评估草稿', async ({ page }) => {
  await mockEvaluation(page, ['bc1', 'native', 'empty'])
  await page.goto('/evaluate')
  const task = page.getByRole('combobox', { name: '训练任务' })
  const slider = page.getByRole('slider', { name: '查看训练数据点' })
  const trials = page.getByPlaceholder('例如 var/trials/pick_place.json')
  await page.getByRole('link', { name: '定位评估输入', exact: true }).click()
  const format = page.locator('[data-layout-id=format]')
  await expect(page.getByRole('link', { name: '定位输入格式' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '收起评估输入' })).toHaveCount(0)
  await expect(format).toBeVisible()
  await expect(format).toContainText('此示例的成功率为 50%')
  await trials.fill('trials.json')
  await page.getByRole('link', { name: '定位训练结果', exact: true }).click()
  await expect(format).toBeHidden()
  await expect(slider).toHaveAttribute('aria-valuetext', '训练步数4000，val_mse 0.01')
  await slider.press('ArrowLeft')
  await expect(slider).toHaveAttribute('aria-valuetext', '训练步数3000，val_mse 0.02')
  await task.selectOption('native')
  await expect(slider).toHaveAttribute('aria-valuetext', '采样序号2，loss 0.13')
  await expect(page.getByText(/日志末段/)).toBeVisible()
  await page.getByRole('combobox', { name: '训练指标' }).selectOption('eval_loss')
  await expect(page.getByText(/目前只有一个数据点/)).toBeVisible()
  await expect(page.getByText('训练步数 2000')).toBeVisible()
  await task.selectOption('empty')
  await expect(page.getByText(/暂无可绘制/)).toBeVisible()
  await expect(slider).toHaveCount(0)
  await page.getByRole('link', { name: '定位评估输入', exact: true }).click()
  await expect(trials).toHaveValue('trials.json')
  await expect(format).toBeVisible()
})

test('训练结果支持空列表、错误提示及刷新恢复', async ({ page }) => {
  await mockEvaluation(page, [])
  await page.goto('/evaluate')
  await expect(page.getByText(/还没有训练任务/)).toBeVisible()
  await mockEvaluation(page, ['bc1'])
  await page.route('**/api/jobs/bc1', route => route.fulfill({ status: 404, json: {} }), { times: 1 })
  const refresh = page.getByRole('button', { name: '刷新训练结果' })
  await refresh.click()
  await expect(page.getByText(/读取训练结果失败/)).toBeVisible()
  await refresh.click()
  await expect(page.getByRole('slider', { name: '查看训练数据点' })).toBeVisible()
})

test('晚到的训练结果不会覆盖新选择', async ({ page }) => {
  await mockEvaluation(page, ['bc1', 'native'])
  let release!: () => void
  const pause = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/jobs/bc1', async route => {
    await pause
    await route.fallback()
  })
  const waiting = page.waitForRequest('**/api/jobs/bc1')
  await page.goto('/evaluate')
  await waiting
  await page.getByRole('combobox', { name: '训练任务' }).selectOption('native')
  const slider = page.getByRole('slider', { name: '查看训练数据点' })
  await expect(slider).toHaveAttribute('aria-valuetext', '采样序号2，loss 0.13')
  const done = page.waitForResponse('**/api/jobs/bc1')
  release()
  await done
  await expect(slider).toHaveAttribute('aria-valuetext', '采样序号2，loss 0.13')
})

test('扫描作业和模型目录，优先使用作业指标，重扫后按目录保留选择', async ({ page }) => {
  await mockEvaluation(page, [])
  const folder = '外部 模型+#1'
  const isolated = { id: 'folder:' + folder, folder, job_id: null, policy: '', status: 'folder' }
  const linked = { id: 'bc1', job_id: 'bc1', folder: 'bc_run', status: 'completed', policy: 'bc' }
  const runs = [linked, isolated, { ...linked, id: 'empty', job_id: 'empty', folder: 'weights_only' }]
  const queried: string[] = []
  await page.route('**/api/training-runs', route => route.fulfill({ json: runs }))
  await page.route('**/api/training-runs/metrics?*', route => {
    const name = new URL(route.request().url()).searchParams.get('folder')!
    queried.push(name)
    return route.fulfill({ json: { metrics: name === folder ? [{ step: 1200, loss: 0.12 }] : [] } })
  })
  await page.goto('/evaluate')
  const task = page.getByRole('combobox', { name: '训练任务' })
  await expect(task.locator('option')).toHaveCount(3)
  await expect(task.locator('option').first()).toContainText('BC · bc_run · 已完成')
  await expect(page.getByRole('slider')).toHaveAttribute('aria-valuetext', '训练步数4000，val_mse 0.01')
  expect(queried).toEqual([])
  await task.selectOption('empty')
  await expect(page.getByText(/仅凭检查点无法还原/)).toBeVisible()
  await task.selectOption(isolated.id)
  await expect(page.getByText('训练步数 1200')).toBeVisible()
  expect(queried).toEqual(['weights_only', folder])
  runs[1] = { ...linked, folder, id: 'missing', job_id: 'missing' }
  await page.route('**/api/jobs/missing', route => route.fulfill({ status: 404, json: {} }))
  await page.getByRole('button', { name: '刷新训练结果' }).click()
  await expect(task).toHaveValue('missing')
  await expect(page.getByText('训练步数 1200')).toBeVisible()
  expect(queried).toEqual(['weights_only', folder, folder])
})
