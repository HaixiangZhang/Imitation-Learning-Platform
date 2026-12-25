import JobsView from './views/JobsView.vue'
import { useStudio } from './stores/studio'
import { loadDefaults } from './lib/layout'
import { createRouter, createWebHistory, START_LOCATION } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'dashboard',
      component: () => import('./views/DashboardView.vue'),
      meta: { title: '工作台' },
      children: [{
        path: 'setup',
        name: 'setup',
        component: () => import('./views/EnvironmentView.vue'),
        meta: { title: '环境准备' },
      }],
    },
    {
      path: '/record',
      name: 'record',
      component: () => import('./views/RecordView.vue'),
      meta: { title: '数据采集' },
    },
    {
      path: '/inspect',
      name: 'inspect',
      component: () => import('./views/InspectView.vue'),
      meta: { title: '数据集检查' },
    },
    {
      path: '/train',
      name: 'train',
      component: () => import('./views/TrainView.vue'),
      meta: { title: '模型训练' },
    },
    {
      path: '/inference',
      name: 'inference',
      component: () => import('./views/InferenceView.vue'),
      meta: { title: '模型推理' },
    },
    {
      path: '/evaluate',
      name: 'evaluate',
      component: () => import('./views/EvaluateView.vue'),
      meta: { title: '实验评估' },
    },
    {
      path: '/jobs',
      name: 'jobs',
      component: JobsView,
      meta: { title: '运行记录' },
    },
    {
      path: '/config',
      name: 'config',
      component: () => import('./views/ConfigView.vue'),
      meta: { title: '配置中心' },
    },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(async (to, from) => {
  if (from !== START_LOCATION) return
  const start = await initialLayout
  if (to.fullPath === '/' && start && start !== '/' && router.resolve(start).matched.length) {
    return { path: start, replace: true }
  }
})
const initialLayout = loadDefaults()

router.afterEach((to, from, failure) => {
  if (!failure && to.path !== from.path) useStudio().clearSelection()
  document.title = `${to.meta.title ?? '工作台'} · ILBench`
})

export default router
