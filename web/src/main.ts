import { panelSize } from './lib/layout'
import { createApp } from 'vue'
import { createPinia } from 'pinia'

import '@fontsource-variable/fraunces'
import '@fontsource-variable/inter'

import App from './App.vue'
import router from './router'
import './styles/tokens.css'
import './styles/base.css'

createApp(App).directive('panel-size', panelSize).use(createPinia()).use(router).mount('#app')
