export type TeleopMode = 'leader' | 'keyboard' | 'hybrid'

export interface TeleopStartRequest {
  mode: TeleopMode
  /** 省略时取 configs/teleop/default.yaml 的 teleop.execute；false 为演练。 */
  execute?: boolean
  confirm: boolean
}

export interface TeleopStartResult {
  ok: boolean
  active: boolean
  mode: TeleopMode | null
  started_at: number | null
  execute: boolean
  /** 键盘单步增量，来自 teleop.step。 */
  step: number
  message: string
}

export interface TeleopStopResult {
  ok: boolean
  active: boolean
}

export interface TeleopStatus {
  active: boolean
  mode: TeleopMode | null
  /** epoch 秒。 */
  started_at: number | null
  execute: boolean
  /** 键盘单步增量，来自 teleop.step。 */
  step: number
  /** 7 维动作：6 个关节 + 夹爪。 */
  last_action: number[] | null
  last_error: string | null
}

export interface TeleopStepResult {
  ok: boolean
  action: number[]
  message: string
}
