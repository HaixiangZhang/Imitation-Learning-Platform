import { expect, test } from '@playwright/test'

test('环境准备页提供离线检查和配套模型的复制命令', async ({ page }) => {
  await page.route('**/api/**', route => route.fulfill({ status: 503, json: { error: 'offline' } }))
  await page.goto('/setup')
  const studio = page.getByRole('button', { name: /检查 Studio 环境/ })
  await expect(studio).toHaveAttribute('title', 'python scripts/check_env.py --web')
  await expect(page.getByRole('button', { name: /检查采集环境/ }))
    .toHaveAttribute('title', 'python scripts/check_env.py --robot')
  await expect(page.getByRole('button', { name: /下载 SmolVLM2 配套模型/ }))
    .toHaveAttribute('title', /--local_dir models\/SmolVLM2-500M-Video-Instruct$/)
})
