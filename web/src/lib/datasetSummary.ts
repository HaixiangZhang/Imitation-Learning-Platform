/** 折叠标题只展示数据集标识，不回显路径、地址或查询参数。 */
export function datasetSummary(repoId: unknown): string {
  const id = typeof repoId === 'string' ? repoId.trim() : ''
  return /^[\p{L}\p{N}_.-]+(?:\/[\p{L}\p{N}_.-]+)?$/u.test(id) ? id : ''
}
