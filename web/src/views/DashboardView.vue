<script setup lang="ts">
import { subCollapsed } from '../lib/subnav'
import { computed, ref, watch } from 'vue'

import { useRoute } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import ExperimentRibbon from '../components/ExperimentRibbon.vue'
import JobList from '../components/JobList.vue'
import SubNav from '../components/SubNav.vue'
import PageHeader from '../components/PageHeader.vue'
import type { Artifacts } from '../api/types'
import { actionLabels } from '../lib/format'
import { useStudio } from '../stores/studio'

const route = useRoute()
const inSetup = computed(() => route.name === 'setup')
const section = ref('使用说明')
const studio = useStudio()
const artifacts = ref<Artifacts | null>(null)
const recent = computed(() => studio.jobs.slice(0, 5))
const runningJob = computed(() => studio.running[0] ?? null)
const activeAction = computed(() => {
  const action = runningJob.value?.action
  return action === 'remote' ? 'inference' : action
})

watch(() => studio.healthCheckedAt, () => {
  if (!inSetup.value && studio.health === 'online' && runningJob.value) void studio.loadJobs()
})

const datasetPath = computed(
  () => artifacts.value?.dataset.path || String(studio.config.dataset?.root ?? '未配置'),
)
const datasetMeta = computed(() => {
  const item = artifacts.value?.dataset
  if (!item) return '读取中…'
  if (!item.exists) return '目录不存在'
  const parts = []
  if (item.episodes != null) parts.push(`${item.episodes} episodes`)
  if (item.frames != null) parts.push(`${item.frames} frames`)
  return parts.join(' · ') || '已发现数据集'
})
const weightsPath = computed(
  () => artifacts.value?.weights.latest || artifacts.value?.weights.path || studio.config.logging?.train_root || '—',
)
const weightsMeta = computed(() => {
  const item = artifacts.value?.weights
  if (!item) return '读取中…'
  return item.count ? `${item.count} 个权重产物` : '暂无权重产物'
})
const jobsMeta = computed(
  () => `${artifacts.value?.jobs.count ?? studio.jobs.length} 条运行记录 · ${studio.running.length} 条运行中`,
)
const configMeta = computed(() => {
  const files = artifacts.value?.configs.files
  return files == null ? '读取中…' : `${files} 个 YAML 配置`
})

async function loadArtifacts() {
  try {
    artifacts.value = await studio.artifacts()
  } catch {
    artifacts.value = null
  }
}

watch(inSetup, active => {
  if (active) return
  section.value = '使用说明'
  loadArtifacts()
  studio.loadJobs()
}, { immediate: true })
</script>

<template>
  <SubNav v-model:section="section" :items="[
    { title: '使用说明', summary: '实验步骤与流程', group: '功能', to: '/', target: '.getting-started' },
    { title: '环境准备', summary: '环境与硬件、文档、遥操作和命令', group: '功能', to: '/setup', active: inSetup },
    { title: '最近运行', summary: inSetup ? '查看任务与状态' : jobsMeta, group: '功能', to: '/', target: '[data-layout-id=recent]' },
    { title: '产物', summary: '数据集、权重与配置', group: '功能', to: '/', target: '[data-layout-id=outputs]' },
  ]" />
  <RouterView v-if="inSetup" />
  <template v-else>
    <PageHeader title="工作台" />

    <section v-show="subCollapsed || section === '使用说明'" class="panel getting-started" aria-labelledby="guide-title">
      <h2 id="guide-title" class="panel-title">使用说明</h2>
      <p>
        首次使用请先前往<RouterLink to="/setup">环境准备</RouterLink>，检查并绑定 Python 环境。
        如需采集数据或连接真机，再手动扫描并核对设备。
      </p>
      <p>点击下方步骤进入对应页面。已有数据集可从检查开始，已有模型可直接进入推理。</p>
      <ExperimentRibbon :active-action="activeAction" />
    </section>

    <div v-if="runningJob" class="running-banner">
      <span class="running-mark"><i class="dot"></i>正在运行</span>
      <span>{{ actionLabels[runningJob.action] || runningJob.action }} · {{ runningJob.policy }}</span>
      <RouterLink class="banner-link" :to="{ path: '/jobs', query: { id: runningJob.id } }">
        查看日志
        <AppIcon name="arrow" class="icon" />
      </RouterLink>
    </div>

    <div v-show="subCollapsed || section !== '使用说明'" class="dashboard-grid">
      <section v-panel-size v-show="subCollapsed || section === '最近运行'" data-layout-id="recent" class="panel">
        <header class="panel-head">
          <span class="panel-title">最近运行</span>
          <RouterLink to="/jobs" class="quiet-link">全部记录</RouterLink>
        </header>
        <div class="panel-body tight panel-scroll">
          <JobList :jobs="recent" />
        </div>
      </section>

      <section v-panel-size v-show="subCollapsed || section === '产物'" data-layout-id="outputs" class="panel">
        <header class="panel-head">
          <span class="panel-title">产物</span>
          <span class="muted">本地文件</span>
        </header>
        <div class="panel-body tight panel-scroll">
          <RouterLink to="/inspect" class="artifact-row">
            <AppIcon name="inspect" class="artifact-icon" />
            <span class="artifact-main">
              <span class="artifact-line">
                <span class="artifact-title">数据集目录</span>
                <span class="artifact-meta">{{ datasetMeta }}</span>
              </span>
              <b class="artifact-path mono">{{ datasetPath }}</b>
            </span>
            <AppIcon name="arrow" class="artifact-arrow" />
          </RouterLink>

          <RouterLink to="/jobs" class="artifact-row">
            <AppIcon name="train" class="artifact-icon" />
            <span class="artifact-main">
              <span class="artifact-line">
                <span class="artifact-title">权重目录</span>
                <span class="artifact-meta">{{ weightsMeta }}</span>
              </span>
              <b class="artifact-path mono">{{ weightsPath }}</b>
            </span>
            <AppIcon name="arrow" class="artifact-arrow" />
          </RouterLink>

          <RouterLink to="/jobs" class="artifact-row">
            <AppIcon name="jobs" class="artifact-icon" />
            <span class="artifact-main">
              <span class="artifact-line">
                <span class="artifact-title">运行输出</span>
                <span class="artifact-meta">{{ jobsMeta }}</span>
              </span>
              <b class="artifact-path mono">{{ artifacts?.jobs.path ?? 'var/jobs' }}</b>
            </span>
            <AppIcon name="arrow" class="artifact-arrow" />
          </RouterLink>

          <RouterLink to="/config" class="artifact-row">
            <AppIcon name="config" class="artifact-icon" />
            <span class="artifact-main">
              <span class="artifact-line">
                <span class="artifact-title">配置目录</span>
                <span class="artifact-meta">{{ configMeta }}</span>
              </span>
              <b class="artifact-path mono">{{ artifacts?.configs.path ?? 'configs' }}</b>
            </span>
            <AppIcon name="arrow" class="artifact-arrow" />
          </RouterLink>
        </div>
      </section>
    </div>
  </template>
</template>

<style scoped>
.getting-started {
  padding: var(--panel-padding);
  resize: none;
}
.getting-started p {
  margin-top: 6px;
  color: var(--ink-soft);
  font-size: 13px;
  line-height: 1.65;
}
.getting-started p a {
  margin-inline: 4px;
  color: var(--clay);
  font-weight: 600;
  text-underline-offset: 3px;
}
.getting-started .ribbon { margin-top: 16px; }

.running-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 16px;
  padding: 10px 14px;
  border: 1px solid var(--line);
  border-left: 2px solid var(--clay);
  border-radius: 8px;
  background: var(--paper);
  color: var(--ink-soft);
  font-size: 12.5px;
}

.running-mark {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--clay);
  font-weight: 580;
}

.banner-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
  color: var(--ink);
  font-size: 12px;
  text-decoration: none;
}

.banner-link:hover {
  color: var(--clay);
}

.dashboard-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.15fr);
  gap: 20px;
  align-items: start;
  margin-top: 22px;
}

.panel-scroll {
  height: 260px;
  overflow-y: auto;
}

.artifact-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
  text-decoration: none;
  transition: background 150ms ease;
}

.artifact-row:last-child {
  border-bottom: 0;
}

.artifact-row:hover {
  background: var(--bone);
}

.artifact-icon {
  flex: none;
  width: 16px;
  height: 16px;
  color: var(--clay);
}

.artifact-main {
  display: grid;
  flex: 1;
  gap: 2px;
  min-width: 0;
}

.artifact-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
}

.artifact-title {
  font-size: 12.5px;
  font-weight: 580;
}

.artifact-meta {
  overflow: hidden;
  color: var(--muted);
  font-size: 10.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-path {
  overflow: hidden;
  font-size: 11px;
  font-weight: 540;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-arrow {
  flex: none;
  width: 13px;
  height: 13px;
  color: var(--muted);
}

.quiet-link {
  color: var(--muted);
  font-size: 11.5px;
  text-decoration: none;
}

.quiet-link:hover {
  color: var(--ink);
}

@media (max-width: 900px) {
  .dashboard-grid {
    grid-template-columns: 1fr;
  }
}
</style>
