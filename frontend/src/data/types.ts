/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type CrossModuleResult = {
  source: { module: string; id: number; entry: EntryRow | null }
  target_module: string
  link_field: string
  items: EntryRow[]
  count: number
}

/** 仓储准入预核记录：校验依据、复检时段与后续实际返回可相互回查。 */
export type WarehousePrecheck = {
  预核编号: string
  模块: string
  批次编号: string | null
  关联检测报告: string | null
  提交内容: Record<string, unknown>
  校验依据: Record<string, unknown>
  错误: string[]
  准入结论: string
  登记口径回执: string
  复检日期: string | null
  复检时段: string | null
  时段状态: string
  时段提示: string
  后续记录: Record<string, unknown>[]
  登记时间: string
}

export type PrecheckResult = {
  ok: boolean
  message: string
  precheck: WarehousePrecheck | null
}

export type RecheckSlot = {
  日期: string
  时段: string
  状态: string
  持有预核: string | null
  批次编号: string | null
  关联检测报告: string | null
  备注: string
  更新时间: string | null
}

export type WithdrawalImpact = {
  report: EntryRow
  prechecks: WarehousePrecheck[]
  affected_todos: EntryRow[]
  slots: RecheckSlot[]
}
