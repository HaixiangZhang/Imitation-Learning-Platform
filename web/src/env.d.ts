/// <reference types="vite/client" />

/** 构建时注入：web/package.json 的 version。 */
declare const __APP_VERSION__: string
/** 构建时注入：构建时刻的 ISO 时间戳。 */
declare const __BUILD_TIME__: string

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<Record<string, never>, Record<string, never>, unknown>
  export default component
}
