<script setup lang="ts">
import { subCollapsed } from '../lib/subnav'
import { ref } from 'vue'

import FoldPanel from '../components/FoldPanel.vue'
import SubNav from '../components/SubNav.vue'
import PageHeader from '../components/PageHeader.vue'
import TrainingCurve from '../components/TrainingCurve.vue'
import { useExperiment } from '../composables/useExperiment'

const parametersOpen = ref(true)
const trials = ref('')
const { busy, message, launch } = useExperiment('evaluate')

async function start() {
  if (!trials.value.trim()) {
    message.value = '请填写试验结果 JSON 路径。'
    return
  }
  await launch({}, { trials: trials.value.trim() })
}
const section = ref('训练结果')
</script>

<template>
  <SubNav v-model:section="section" :items="[
    { group: '参数', title: '评估输入', icon: 'config', target: '[data-layout-id=input]', summary: busy ? '正在提交' : '试验结果 JSON' },
    { group: '参数', title: '输入格式', icon: 'terminal', target: '[data-layout-id=format]', summary: '查看数据示例' },
    { group: '功能', title: '训练结果', icon: 'evaluate', target: '[data-layout-id=training-curve]', summary: '任务指标与训练曲线' },
  ]" />
  <PageHeader
    title="实验评估"
    description="查看训练曲线，或从试验结果 JSON 计算任务成功率。"
  >
    <template #actions>
      <RouterLink to="/jobs" class="btn ghost">运行记录</RouterLink>
    </template>
  </PageHeader>

  <div class="experiment-layout evaluation-layout">
    <TrainingCurve v-show="subCollapsed || section === '训练结果'" />
    <FoldPanel v-show="subCollapsed || section === '评估输入'" v-panel-size data-layout-id="input" title="评估输入" v-model:open="parametersOpen">
      <div class="panel-body">
        <label class="field wide">
          <span class="field-label">试验结果 JSON 路径</span>
          <input
            v-model="trials"
            type="text"
            placeholder="例如 var/trials/pick_place.json"
            :disabled="busy"
          />
          <span class="field-hint">
            文件是一个数组，每一项都必须有布尔字段 <span class="inline-code">success</span>。
          </span>
        </label>

        <div class="form-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn primary" type="button" :disabled="busy" @click="start">
            {{ busy ? '正在提交…' : '生成评估摘要' }}
          </button>
        </div>
      </div>
    </FoldPanel>

    <aside v-show="subCollapsed || section === '输入格式'" class="experiment-aside">
      <section v-panel-size data-layout-id="format" class="panel">
        <header class="panel-head"><span class="panel-title">输入格式</span></header>
        <div class="panel-body">
          <pre class="code-block">[
  {"success": true},
  {"success": false}
]</pre>
          <p class="panel-note">
            此示例的成功率为 50%。请在原始记录里保留失败原因和超时信息。
          </p>
        </div>
      </section>
    </aside>
  </div>
</template>

<style scoped>
.evaluation-layout { row-gap: 16px; }
.evaluation-layout > .training-curve { grid-column: 1 / -1; margin-bottom: 0; }
.evaluation-layout > .experiment-aside { min-width: 0; }
.evaluation-layout > :deep(.column-grip) { grid-row: 2; }
@container main (min-width: 741px) {
  .dual-focus .content > .evaluation-layout.experiment-layout:has(> .column-grip) {
    grid-template-columns: clamp(280px, var(--split-width, 38%), min(50%, 100% - 320px)) minmax(0, 1fr);
    grid-template-rows: max-content 1fr;
  }
  .dual-focus .evaluation-layout > :deep(.column-grip) { grid-row: 1 / 3; }
  .dual-focus .evaluation-layout > .training-curve { grid-column: 2; grid-row: 1 / 3; }
  .dual-focus .evaluation-layout > .experiment-aside { grid-column: 1; position: static; }
}
</style>
