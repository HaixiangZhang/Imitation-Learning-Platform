<script setup lang="ts">
import { ref } from 'vue'

import PageHeader from '../components/PageHeader.vue'
import { useExperiment } from '../composables/useExperiment'

const trials = ref('')
const { busy, message, launch } = useExperiment('evaluate')

async function start() {
  if (!trials.value.trim()) {
    message.value = '请填写试验结果 JSON 路径。'
    return
  }
  await launch({}, { trials: trials.value.trim() })
}
</script>

<template>
  <PageHeader
    title="实验评估"
    description="读取真实试验结果 JSON，计算成功率。不在界面里生成模拟数据。"
  >
    <template #actions>
      <RouterLink to="/jobs" class="btn ghost">运行记录</RouterLink>
    </template>
  </PageHeader>

  <div class="experiment-layout">
    <section v-panel-size data-layout-id="input" class="panel">
      <header class="panel-head">
        <span class="panel-title">评估输入</span>
        <span class="tag" data-kind="shared">真实结果</span>
      </header>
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
    </section>

    <aside class="experiment-aside">
      <section v-panel-size data-layout-id="format" class="panel">
        <header class="panel-head"><span class="panel-title">输入格式</span></header>
        <div class="panel-body">
          <pre class="code-block">[
  {"success": true},
  {"success": false},
  {"success": true}
]</pre>
          <p class="panel-note">
            评估只汇总成功率。成功率不能替代真机表现，失败原因和超时仍应记录在原始试验数据里。
          </p>
        </div>
      </section>
    </aside>
  </div>
</template>
