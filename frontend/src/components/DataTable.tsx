import { useMemo, useState, type ReactNode } from 'react'
import { cx } from './ui'
import type { Row } from '../lib/api'

export interface Col {
  key: string
  label: string
  align?: 'left' | 'right'
  render?: (row: Row) => ReactNode
  sortable?: boolean
  width?: number
}

/** frozen：前几列左右滑动时固定（这些列需要设 width） */
export function DataTable({ cols, rows, onRowClick, maxHeight = 560, initialSort, pageSize = 100, rowKey = 'code', frozen = 0 }: {
  cols: Col[]; rows: Row[]; onRowClick?: (r: Row) => void; maxHeight?: number
  initialSort?: { key: string; desc: boolean }; pageSize?: number; rowKey?: string; frozen?: number
}) {
  // 固定列的 left 偏移 = 前面固定列宽度之和
  const lefts = cols.slice(0, frozen).reduce<number[]>((a, _c, i) => [...a, i ? a[i - 1] + (cols[i - 1].width ?? 0) : 0], [])
  const stick = (i: number) => (i < frozen ? { position: 'sticky' as const, left: lefts[i], width: cols[i].width, minWidth: cols[i].width, maxWidth: cols[i].width } : undefined)
  const edge = (i: number) => i === frozen - 1 && 'shadow-[inset_-1px_0_0_var(--color-line)]'
  const [sort, setSort] = useState(initialSort ?? null)
  const [limit, setLimit] = useState(pageSize)
  const sorted = useMemo(() => {
    if (!sort) return rows
    const m = sort.desc ? -1 : 1
    return [...rows].sort((a, b) => {
      const x = a[sort.key], y = b[sort.key]
      if (x == null && y == null) return 0
      if (x == null) return 1
      if (y == null) return -1
      return (x > y ? 1 : x < y ? -1 : 0) * m
    })
  }, [rows, sort])
  const shown = sorted.slice(0, limit)
  return (
    <div className="overflow-auto" style={{ maxHeight }}>
      <table className="w-full border-collapse text-[13px]">
        <thead className="sticky top-0 z-10 bg-surface">
          <tr>
            {cols.map((c, i) => {
              const active = sort?.key === c.key
              const can = c.sortable !== false
              return (
                <th key={c.key} style={stick(i) ?? { width: c.width }}
                  onClick={() => can && setSort(s => (s?.key === c.key ? { key: c.key, desc: !s.desc } : { key: c.key, desc: true }))}
                  className={cx('border-b border-line bg-surface px-3 py-2.5 text-[12px] font-medium whitespace-nowrap select-none', i < frozen && 'z-20', edge(i),
                    c.align === 'right' ? 'text-right' : 'text-left', can && 'cursor-pointer hover:text-text',
                    active ? 'text-accent-text' : 'text-muted')}>
                  {c.label}{active && (sort!.desc ? ' ↓' : ' ↑')}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr key={r[rowKey] ?? i} onClick={() => onRowClick?.(r)}
              className={cx('group border-b border-line/70 transition-colors', onRowClick && 'cursor-pointer hover:bg-surface-2')}>
              {cols.map((c, i) => (
                <td key={c.key} style={stick(i)} className={cx('num px-3 py-2.5 whitespace-nowrap', c.align === 'right' && 'text-right',
                  i < frozen && cx('z-[5] bg-surface', onRowClick && 'group-hover:bg-surface-2'), edge(i))}>
                  {c.render ? c.render(r) : (r[c.key] ?? '—')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {sorted.length > limit && (
        <button onClick={() => setLimit(l => l + pageSize)} className="w-full cursor-pointer py-3 text-[13px] text-accent-text hover:bg-surface-2">
          显示更多（{sorted.length - limit} 条）
        </button>
      )}
    </div>
  )
}
