/** 结果的计算时间；数据更新后先显示旧结果，同时在后台重算 */
export function ResultStatus({ at, updating }: { at: string; updating: boolean }) {
  return <span className={updating ? 'text-warn' : ''}>{updating ? `先显示 ${at} 的结果，数据有更新，正在重算…` : at ? `计算于 ${at}` : ''}</span>
}
