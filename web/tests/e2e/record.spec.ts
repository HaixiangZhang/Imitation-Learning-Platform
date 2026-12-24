import { expect, test, type Page } from '@playwright/test'

async function mockRecord(page: Page) {
  const config = {
    record: {
      dataset_name: null, resume: false, fps: 30, episodes: 2, episode_time_s: 30,
      reset_time_s: 5, auto_inspect: true, operator: '', scene: '', notes: '',
    },
    dataset: { root: 'data/default' }, teleop: { mode: 'leader' },
    task: { instruction: '默认任务' }, camera: { devices: {}, keys: [] },
    robot: { type: 'fake', plugin: 'fake', args: {} },
  }
  const settings = {
    revision: 'a',
    values: { 'teleop.mode': 'hybrid', 'task.instruction': '上次的任务' },
    history: { instructions: ['上次的任务', '放入盒子'], dataset_names: ['box_01'] },
  }
  const posts: string[] = []
  await page.route('**/api/**', (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (request.method() === 'POST') {
      posts.push(path)
      if (path === '/api/record/settings') {
        const body = request.postDataJSON()
        expect(body.revision).toBe('a')
        settings.revision = 'b'
        settings.values = body.changes
      }
    }
    const data: Record<string, unknown> = {
      '/api/layout': { start: '/', width: 232, collapsed: false, pages: {} },
      '/api/config': config, '/api/record/settings': settings, '/api/stream': { cameras: [], remote: {} },
      '/api/policies': ['bc'], '/api/jobs': [], '/api/hardware/preflight': { ok: false, checks: [] },
    }
    return route.fulfill({ json: data[path] ?? {} })
  })
  await page.goto('/record')
  await page.getByRole('button', { name: '收起子侧边栏' }).click()
  return posts
}

test('采集历史可点击和手输，保存只提交采集差异，刷新恢复参数并重置安全确认', async ({ page }) => {
  const posts = await mockRecord(page)
  const mode = page.getByRole('combobox', { name: /遥操作类型/ })
  const task = page.getByRole('combobox', { name: '任务指令' })
  const name = page.getByRole('combobox', { name: '数据集文件名' })
  const confirm = page.getByRole('checkbox', { name: /我已确认/ })
  await expect(mode).toHaveValue('hybrid')
  await expect(task).toHaveValue('上次的任务')
  await task.click()
  await page.getByRole('option', { name: '放入盒子' }).click()
  await expect(task).toHaveValue('放入盒子')
  await name.click()
  await name.press('ArrowDown')
  await name.press('Enter')
  await expect(name).toHaveValue('box_01')
  await expect(page.getByLabel(/本地路径/)).toHaveValue('')
  await page.getByLabel(/本地路径/).fill('data/another')
  await expect(name).toHaveValue('')
  await name.fill('box_02')
  await mode.selectOption('keyboard')
  await confirm.check()
  const save = page.waitForRequest(request => request.url().endsWith('/record/settings') && request.method() === 'POST')
  await page.getByRole('button', { name: '保存参数' }).click()
  const changes = {
    'teleop.mode': 'keyboard', 'task.instruction': '放入盒子',
    'record.dataset_name': 'box_02', 'dataset.root': null,
  }
  expect((await save).postDataJSON()).toEqual({ revision: 'a', changes })
  await expect(page.getByText(/采集参数已保存/)).toBeVisible()
  expect(posts).toEqual(['/api/record/settings'])
  await page.reload()
  await expect(mode).toHaveValue('keyboard')
  await expect(name).toHaveValue('box_02')
  await expect(task).toHaveValue('放入盒子')
  await expect(confirm).not.toBeChecked()
  await expect(page.getByRole('button', { name: '开始采集' })).toBeDisabled()
  await confirm.check()
  const preflight = page.waitForRequest('**/api/hardware/preflight')
  await page.getByRole('button', { name: '开始采集' }).click()
  expect((await preflight).postDataJSON()).toEqual({ config: changes })
  await expect(page.getByText(/硬件预检未通过/)).toBeVisible()
  expect(posts).not.toContain('/api/launch')
})

test('采集参数保存冲突保留草稿，空指令不提交', async ({ page }) => {
  const posts = await mockRecord(page)
  const task = page.getByRole('combobox', { name: '任务指令' })
  const save = page.getByRole('button', { name: '保存参数' })
  await task.fill(' ')
  await save.click()
  await expect(page.getByText('请填写任务指令')).toBeVisible()
  expect(posts).toEqual([])
  await page.route('**/api/record/settings', route => route.fulfill({ status: 409, json: { error: '冲突' } }))
  await task.fill('移动到右侧')
  await save.click()
  await expect(page.getByText(/已被其他页面修改/)).toBeVisible()
  await expect(task).toHaveValue('移动到右侧')
})

test('同页采集、监控、保持、确认回零和优先失能', async ({ page }) => {
  await mockRecord(page)
  const job = { id: 'live', action: 'record', status: 'running', teleop_mode: 'hybrid', gripper: 'file', created: 1 }
  const actions: string[] = []
  let phase = 'active'
  let frames = 0
  let token = 'active-0'
  let paused = false
  await page.route('**/api/hardware/preflight', r => r.fulfill({ json: { ok: true } }))
  await page.route('**/api/launch', r => r.fulfill({ json: job }))
  await page.route('**/api/detail?id=live', r => r.fulfill({ json: { job, log: 'Recording episode 0' } }))
  await page.route('**/api/jobs/live/record', r => {
    if (r.request().method() === 'POST') {
      const body = r.request().postDataJSON()
      expect(body.token).toBe(token)
      actions.push(body.action)
      if (body.action === 'return') expect(body.confirm).toBe(true)
      if (body.action !== 'cancel') {
        phase = body.action === 'hold' ? 'holding' : body.action === 'return' ? 'returning' : 'disabled'
        token = phase + actions.length
      } else {
        paused = true
      }
      return r.fulfill({ json: { ok: true } })
    }
    return r.fulfill({ json: { phase, token, cameras: ['cam'] } })
  })
  await page.route('**/api/jobs/live/frame?*', r => {
    frames++
    return r.fulfill({ status: 404 })
  })
  await page.getByRole('checkbox', { name: /我已确认/ }).check()
  await page.getByRole('button', { name: '开始采集' }).click()
  await expect(page.getByText('Recording episode 0')).toBeVisible()
  await expect(page).toHaveURL(/\/record$/)
  await expect(page.getByRole('button', { name: '展开采集参数' })).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: '任务指令' })).toBeHidden()
  await expect(page.getByText(/暂时无法获取录制帧/)).toBeVisible()
  await expect.poll(() => frames).toBeGreaterThan(1)
  await page.getByLabel('展开子侧边栏').click()
  await page.getByLabel('定位相机画面').click()
  await expect(page.getByRole('button', { name: '立即失能' })).toBeVisible()
  await expect(page.getByText('测试相机')).toHaveCount(0)
  await page.getByLabel('收起子侧边栏').click()
  await page.getByRole('button', { name: '解除跟随并保持' }).click()
  const home = page.getByRole('button', { name: '回零并失能' })
  await expect(home).toBeDisabled()
  const check = page.getByRole('checkbox', { name: /回零路径/ })
  await check.check()
  await page.getByRole('button', { name: '取消', exact: true }).click()
  await expect(check).toHaveCount(0)
  expect(actions).toEqual(['hold'])
  await home.click()
  await expect(check).not.toBeChecked()
  await check.check()
  await home.click()
  await expect(page.getByText('正在回零')).toBeVisible()
  const cancel = page.getByRole('button', { name: '取消回零' })
  await cancel.click()
  await expect.poll(() => paused).toBe(true)
  await expect(cancel).toBeDisabled()
  const disable = page.getByRole('button', { name: '立即失能' })
  await expect(disable).toBeEnabled()
  phase = 'holding'
  token = 'holding-after-cancel'
  await expect(check).toBeEnabled()
  await expect(check).not.toBeChecked()
  await expect(home).toBeDisabled()
  await check.check()
  await home.click()
  await expect(cancel).toBeEnabled()
  await disable.click()
  await expect.poll(() => actions).toEqual(['hold', 'return', 'cancel', 'return', 'disable'])
  await expect(page.getByText(/采集任务正在收尾/)).toBeVisible()
  await expect(page.locator('.record-control')).toHaveCount(0)
  await expect(page.getByText('测试相机')).toHaveCount(0)
  job.status = 'stopped'
  await expect(page.getByText('采集终端')).toHaveCount(0)
  await expect(page.getByRole('link', { name: '查看运行记录' })).toHaveAttribute('href', '/jobs?id=live')
  await expect(page.getByRole('combobox', { name: '任务指令' })).toBeVisible()
  await expect(page.getByRole('checkbox', { name: /我已确认/ })).not.toBeChecked()
  await expect(page.getByRole('button', { name: '测试相机' })).toBeVisible()
})

test('窄栏不遮挡，导航和卡片可调整并恢复', async ({ page }) => {
  await page.setViewportSize({ width: 1330, height: 930 })
  await mockRecord(page)
  const nav = page.locator('.sidebar')
  const width = async () => (await nav.boundingBox())!.width
  await expect(page.getByRole('button', { name: '收起侧边栏' })).toBeVisible()
  const original = await width()
  await page.getByRole('separator', { name: '调整侧边栏宽度' }).press('ArrowRight')
  await expect.poll(width).toBeGreaterThan(original)
  await page.getByRole('button', { name: '收起侧边栏' }).click()
  await expect.poll(width).toBeLessThan(100)
  await page.getByRole('button', { name: '展开侧边栏' }).click()
  await expect(page.locator('.parameters')).toHaveCSS('resize', 'both')
  const grip = page.getByRole('separator', { name: '调整左右栏宽度' })
  await grip.press('ArrowLeft')
  await expect(page.locator('.record-layout')).toHaveClass(/split-adjusted/)
  await page.getByRole('button', { name: '恢复默认布局' }).click()
  await expect.poll(width).toEqual(original)
  await page.setViewportSize({ width: 390, height: 840 })
  const name = page.getByRole('combobox', { name: '数据集文件名' })
  await name.fill('a'.repeat(64))
  await expect.poll(() => page.locator('.parameters').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  expect(await page.evaluate(() => document.body.scrollWidth <= innerWidth)).toBe(true)
})

test('历史删除可取消，持久更新且保留其他草稿', async ({ page }) => {
  await mockRecord(page)
  const task = page.getByRole('combobox', { name: '任务指令' })
  const name = page.getByRole('combobox', { name: '数据集文件名' })
  await name.fill('draft_01')
  let count = 0
  await page.route('**/api/record/history/delete', route => {
    count++
    expect(route.request().postDataJSON()).toEqual({
      revision: 'a', field: 'task.instruction', value: '上次的任务', confirm: true,
    })
    return route.fulfill({ json: { revision: 'b', values: { 'task.instruction': '' },
      history: { instructions: ['放入盒子'], dataset_names: ['box_01'] } } })
  })
  const cross = page.getByRole('button', { name: '删除任务指令历史项 上次的任务' })
  await task.click()
  page.once('dialog', dialog => dialog.dismiss())
  await cross.click()
  expect(count).toBe(0)
  await task.click()
  page.once('dialog', dialog => dialog.accept())
  await cross.click()
  await expect(task).toHaveValue('')
  await expect(name).toHaveValue('draft_01')
  await task.click()
  await expect(cross).toHaveCount(0)
  await expect(page.getByRole('option', { name: '放入盒子' })).toBeVisible()
  expect(count).toBe(1)
})

test('快速失败后在参数和终端间切换，保留日志和报错', async ({ page }) => {
  await mockRecord(page)
  await expect(page.locator('[data-layout-id="record-dataset"], [data-layout-id="record-safety"]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '收起采集参数' })).toHaveCount(0)
  const job = { id: 'fast', action: 'record', status: 'running', created: 1 }
  await page.route('**/api/hardware/preflight', r => r.fulfill({ json: { ok: true } }))
  await page.route('**/api/launch', r => r.fulfill({ json: job }))
  await page.route('**/api/detail?id=fast', r => r.fulfill({ json: {
    job: { ...job, status: 'failed', returncode: 1 }, log: 'FileNotFoundError: lerobot-record',
  } }))
  await page.getByRole('checkbox', { name: /我已确认/ }).check()
  await page.getByRole('button', { name: '开始采集' }).click()
  await expect(page.getByText('FileNotFoundError: lerobot-record')).toBeInViewport()
  await page.getByLabel('展开子侧边栏').click()
  await page.getByLabel('定位采集参数').click()
  await expect(page.getByRole('combobox', { name: '任务指令' })).toBeVisible()
  await page.getByLabel('定位采集终端').click()
  await expect(page.getByRole('alert').filter({ hasText: '退出码 1' })).toBeVisible()
  await page.getByLabel('收起子侧边栏').click()
  await expect(page.getByText('FileNotFoundError: lerobot-record')).toBeInViewport()
  await expect(page.getByRole('checkbox', { name: /我已确认/ })).not.toBeChecked()
  await expect(page).toHaveURL(/\/record$/)
})

test('数据集叉号先确认，成功后重新扫描并清除预览', async ({ page }) => {
  await mockRecord(page)
  const path = 'data/recordings/tomato_01'
  let removed = false
  await page.route('**/api/dataset/scan', r => r.fulfill({ json: {
    exists: true, datasets: removed ? [] : [{ path, name: 'tomato_01', delete_revision: 'rev' }],
  } }))
  await page.route('**/api/dataset/preview', r => r.fulfill({ json: { exists: true, path, stats: [], features: [] } }))
  await page.route('**/api/dataset/delete', r => {
    expect(r.request().postDataJSON()).toEqual({ path, revision: 'rev', confirm: true })
    removed = true
    return r.fulfill({ json: { ok: true, path } })
  })
  await page.goto('/inspect')
  await page.getByRole('button', { name: '展开子侧边栏' }).click()
  await page.getByRole('link', { name: '定位数据集来源', exact: true }).click()
  await page.getByRole('button', { name: '扫描 data 目录' }).click()
  const cross = page.getByRole('button', { name: '删除数据集 tomato_01' })
  await page.locator('.scan-row').click()
  page.once('dialog', d => d.dismiss())
  await cross.click()
  expect(removed).toBe(false)
  page.once('dialog', d => d.accept())
  await cross.click()
  await expect(cross).toHaveCount(0)
  await page.getByRole('link', { name: '定位数据预览' }).click()
  await expect(page.getByText('请选择其他数据集')).toBeVisible()
  expect(removed).toBe(true)
})

for (const status of ['failed', 'completed']) {
  test(`采集 ${status} 后只恢复未手动关闭的预览，保留终端`, async ({ page }) => {
    await mockRecord(page)
    const job = { id: 'handoff', action: 'record', status: 'running', created: 1 }
    let end = false
    let occupied = false
    const opened: string[] = []
    await page.route('**/api/stream', r => r.fulfill({ json: {
      enabled: true, occupied, remote: {}, cameras: [{ name: 'front' }, { name: 'wrist' }],
    } }))
    await page.route('**/api/stream/*/mjpeg?*', r => {
      opened.push(new URL(r.request().url()).pathname.split('/')[3])
      return r.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>' })
    })
    await page.route('**/api/hardware/preflight', r => r.fulfill({ json: { ok: true } }))
    await page.route('**/api/launch', r => r.fulfill({ json: job }))
    await page.route('**/api/detail?id=handoff', r => r.fulfill({ json: {
      job: end ? { ...job, status } : job, log: end ? 'terminal retained' : 'record active',
    } }))
    await page.route('**/api/jobs/handoff/record', r => r.fulfill({ json: { phase: 'active', cameras: [] } }))
    await page.reload()
    const wrist = page.locator('.stream-tile').filter({ hasText: 'wrist' })
    await wrist.getByRole('button', { name: '预览' }).click()
    await expect(wrist.getByRole('img')).toBeVisible()
    await wrist.getByRole('button', { name: '停止' }).click()
    await page.getByRole('checkbox', { name: /我已确认/ }).check()
    await page.getByRole('button', { name: '开始采集' }).click()
    await expect(page.getByText('record active')).toBeVisible()
    expect(opened).toEqual(['wrist'])
    occupied = true
    end = true
    await expect(page.getByText('terminal retained')).toBeVisible()
    await expect(wrist.getByText('相机正在被任务使用')).toBeVisible()
    expect(opened).toEqual(['wrist'])
    occupied = false
    await expect(page.getByRole('img', { name: 'front' })).toBeVisible()
    await expect(wrist.getByRole('button', { name: '预览' })).toBeVisible()
    expect(opened).toEqual(['wrist', 'front'])
    await expect(page.getByText('terminal retained')).toBeVisible()
  })
}

test('续录进度、恢复场景提示和快捷键随阶段更新，键盘步进不会结束本条', async ({ page }) => {
  await mockRecord(page)
  const job = { id: 'episodes', action: 'record', status: 'running', teleop_mode: 'keyboard', created: 1 }
  let progress = { episode: 8, index: 1, total: 3, stage: 'recording', token: 'one', native: false }
  const commands: string[] = []
  await page.route('**/api/hardware/preflight', r => r.fulfill({ json: { ok: true } }))
  await page.route('**/api/launch', r => r.fulfill({ json: job }))
  await page.route('**/api/detail?id=episodes', r => r.fulfill({ json: { job, log: '' } }))
  await page.route('**/api/jobs/episodes/record', r => {
    if (r.request().method() === 'POST') {
      const body = r.request().postDataJSON()
      commands.push(body.token + '/' + body.action)
      return r.fulfill({ json: { ok: true } })
    }
    return r.fulfill({ json: { phase: 'active', token: 'active', progress, cameras: [] } })
  })
  await expect(page.getByText('机器人参数')).toHaveCount(0)
  await page.getByRole('checkbox', { name: /我已确认/ }).check()
  await page.getByRole('button', { name: '开始采集' }).click()
  await expect(page.getByText('第8条：录制中')).toBeVisible()
  await expect(page.getByText('本次 1 / 3')).toBeVisible()
  const bar = page.locator('.record-control > .actions').first()
  await expect(bar.getByRole('button', { name: '解除跟随并保持' })).toBeVisible()
  await expect(bar.getByRole('button', { name: '立即失能' })).toBeVisible()
  await page.keyboard.press('n')
  expect(commands).toEqual([])
  const keys = page.locator('.record-keys')
  await keys.click()
  await keys.press('ArrowRight')
  await keys.press('n')
  await expect.poll(() => commands).toEqual(['one/next'])
  progress = { ...progress, stage: 'reset', token: 'two', native: true }
  await expect(page.getByText('第8条：录制完毕，请恢复场景')).toBeVisible()
  await expect(page.getByRole('button', { name: /→.*场景已恢复/ })).toBeVisible()
  await page.getByRole('button', { name: /重录本条/ }).click()
  await expect.poll(() => commands).toEqual(['one/next', 'two/retry'])
  progress = { ...progress, stage: 'saving', token: 'three' }
  await expect(page.getByText('第8条：正在保存')).toBeVisible()
  await expect(page.getByRole('button', { name: /重录本条/ })).toHaveCount(0)
})
