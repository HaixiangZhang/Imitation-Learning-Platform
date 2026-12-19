export type TeleopMode = 'leader' | 'keyboard' | 'hybrid'

export type TeleopPhase = 'idle' | 'following' | 'keyboard' | 'holding' | 'returning'

export interface TeleopStartRequest {
  mode: TeleopMode
  /** 省略时取 configs/teleop/default.yaml 的 teleop.execute；false 为演练。 */
  execute?: boolean
  confirm: boolean
}

export interface TeleopStartResult {
  ok: boolean
  active: boolean
  phase: TeleopPhase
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
  return_generation?: number
  active: boolean
  phase: TeleopPhase
  mode: TeleopMode | null
  /** epoch 秒。 */
  started_at: number | null
  execute: boolean
  /** 键盘单步增量，来自 teleop.step。 */
  step: number
  /** 7 维动作：6 个关节 + 夹爪。 */
  last_action: number[] | null
  last_error: string | null
  follow_metrics?: {
    hz: number
    frames: number
    read_ms: number
    send_ms: number
    retries: number
    step_clips: number[]
    travel_clips: number[]
    peak_error_rad: number[]
    peak_speed_rad_s: number[]
  } | null
}

export interface TeleopStepResult {
  ok: boolean
  action: number[]
  message: string
}
