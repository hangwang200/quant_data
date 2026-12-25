import { useMemo, useState } from 'react'
import { Card, Loading } from './ui'
import { useFetch } from '../lib/hooks'
import { fmt, shortCode } from '../lib/format'
import type { Row } from '../lib/api'

interface Cand { sectors: string[]; rows: Row[] }
export const DRAG_TYPE = 'application/x-company'

/** 公司候选列表：按行业大类 / 细分行业筛选，行内按流通市值从大到小；可拖入对比区，也可点 + 添加 */
export function CompanyList({ picked, onAdd, full }: { picked: string[]; onAdd: (r: Row) => void; full: boolean }) {
  const { data, loading } = useFetch<Cand>('/api/compare/candidates')
  const [sector, setSector] = useState('')
  const [industry, setIndustry] = useState('')
  const [q, setQ] = useState('')

  const inSector = useMemo(() => (data?.rows ?? []).filter(r => !sector || r.sector === sector), [data, sector])
  const industries = useMemo(() => {
    const m = new Map<string, number>()
    inSector.forEach(r => m.set(r.industry ?? '未分类', (m.get(r.industry ?? '未分类') ?? 0) + 1))
    return [...m].sort((a, b) => b[1] - a[1])
  }, [inSector])
  const rows = useMemo(() => inSector.filter(r =>
    (!industry || r.industry === industry) && (!q || r.name?.includes(q) || r.code.includes(q))), [inSector, industry, q])

  return (
    <Card title="公司列表" extra={<span className="text-[11px] text-faint">拖到右侧或点 +</span>} pad={false}>
      <div className="flex flex-col gap-2 p-4 pb-2">
        <select className="field" value={sector} onChange={e => { setSector(e.target.value); setIndustry('') }}>
          <option value="">全部行业大类</option>
          {data?.sectors.map(s => <option key={s} value={s}>{s}</option>)}
        </select>
        <select className="field" value={industry} onChange={e => setIndustry(e.target.value)}>
          <option value="">全部细分行业（{industries.length}）</option>
          {industries.map(([k, n]) => <option key={k} value={k}>{k}（{n}）</option>)}
        </select>
        <input className="field" placeholder="筛选名称或代码…" value={q} onChange={e => setQ(e.target.value)} />
        <div className="text-[11px] text-faint">共 {rows.length} 家 · 按流通市值（亿元）从大到小</div>
      </div>
      {loading ? <Loading /> : (
        <ul className="max-h-[62vh] overflow-auto border-t border-line">
          {rows.slice(0, 300).map(r => {
            const on = picked.includes(r.code)
            return (
              <li key={r.code} draggable={!on}
                onDragStart={e => { e.dataTransfer.setData(DRAG_TYPE, JSON.stringify({ code: r.code, name: r.name })); e.dataTransfer.effectAllowed = 'copy' }}
                className={`flex items-center justify-between gap-2 border-b border-line/60 px-4 py-2 text-[13px] ${on ? 'opacity-40' : 'cursor-grab hover:bg-surface-2'}`}>
                <span className="min-w-0 truncate"><span className="font-medium">{r.name}</span> <span className="num text-faint">{shortCode(r.code)}</span></span>
                <span className="flex shrink-0 items-center gap-2">
                  <span className="num text-[12px] text-muted">{fmt(r.float_mv, 0)}</span>
                  <button disabled={on || full} title={on ? '已添加' : full ? '最多 6 家' : '添加'} onClick={() => onAdd(r)}
                    className="h-5 w-5 cursor-pointer rounded border border-line text-muted enabled:hover:text-accent-text disabled:cursor-default">{on ? '✓' : '+'}</button>
                </span>
              </li>
            )
          })}
          {rows.length > 300 && <li className="px-4 py-2 text-[12px] text-faint">仅显示前 300 家，请用筛选缩小范围</li>}
        </ul>
      )}
    </Card>
  )
}
