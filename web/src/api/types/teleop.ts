export type TeleopMode = 'leader' | 'keyboard'

export interface TeleopStartRequest {
  mode: TeleopMode
  /** false 为演练：只维护会话状态，不打开串口、不下发电机指令。 */
  execute: boolean
  confirm: boolean
}

export interface TeleopStartResult {
  ok: boolean
  active: boolean
  mode: TeleopMode | null
  started_at: number | null
  execute: boolean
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
  /** 7 维动作：6 个关节 + 夹爪。 */
  last_action: number[] | null
  last_error: string | null
}

export interface TeleopStepResult {
  ok: boolean
  action: number[]
  message: string
}
