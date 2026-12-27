import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge, Button, Card, ErrorBox, Loading, Segmented } from './ui'
import { DataTable, type Col } from './DataTable'
import { StarButton, useWatch } from './WatchControls'
import { api, type Row } from '../lib/api'
import { useMeta } from '../lib/meta'
import { fmt, ratio, shortCode, trendClass } from '../lib/format'

interface Data { date: string; next_date: string | null; groups: number; dates: string[]; rows: Row[]; unit: string }

/** 某个调仓日各分组的股票。body 为单因子分析的请求参数，变化时回到最近一期 */
export function GroupMembers({ body, label }: { body: Record<string, unknown>; label: string }) {
  const nav = useNavigate()
  const watch = useWatch()
  const { meta } = useMeta()
  const key = JSON.stringify(body)
  const [pick, setPick] = useState<{ key: string; date: string | null }>({ key, date: null })
  const date = pick.key === key ? pick.date : null
  const [group, setGroup] = useState<number | null>(null)
  const [data, setData] = useState<Data | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    setBusy(true); setErr(null)
    api.post<Data>('/api/analysis/members', { ...JSON.parse(key), date })
      .then(d => { if (live) setData(d) }).catch(e => { if (live) { setErr((e as Error).message); setData(null) } })
      .finally(() => { if (live) setBusy(false) })
    return () => { live = false }
  }, [key, date])

  const G = data?.groups ?? 5
  const g = group && group <= G ? group : G
  // 后端已按组别、分数从好到差排序，前 N 只就是最前面的 N 行
  const [top, setTop] = useState(0)
  const rows = (top ? (data?.rows ?? []).slice(0, top) : (data?.rows ?? []).filter(r => r.group === g)).map((r, i) => ({ ...r, rank: i + 1 } as Row))
  const mean = (xs: Row[]) => { const v = xs.map(r => r.ret).filter(x => x != null) as number[]; return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null }
  const i = data ? data.dates.indexOf(data.date) : -1   // dates 从新到旧
  const go = (d?: string) => d && setPick({ key, date: d })
  const cols: Col[] = [
    { key: '_w', label: '关注', sortable: false, width: 48, render: r => <StarButton on={watch.map.has(r.code)} onClick={() => watch.toggle(r.code, r.name)} /> },
    { key: 'rank', label: '名次', align: 'right' },
    { key: 'name', label: '股票', render: r => <div><div className="font-medium">{r.name} {!top && r.is_new && <Badge tone="warn">新进</Badge>}</div><div className="text-[11px] text-faint">{shortCode(r.code)}</div></div> },
    { key: 'industry', label: '行业', render: r => <span className="text-muted">{r.industry ?? '—'}</span> },
    { key: 'value', label: label, align: 'right', render: r => <b>{fmt(r.value, 2)}{data?.unit === '%' ? '%' : ''}</b> },
    { key: 'pe_ttm', label: 'PE', align: 'right', render: r => fmt(r.pe_ttm, 1) },
    { key: 'pb', label: 'PB', align: 'right', render: r => fmt(r.pb, 2) },
    { key: 'float_mv', label: '市值(亿)', align: 'right', render: r => fmt(r.float_mv, 0) },
    { key: 'close', label: '当日收盘', align: 'right', render: r => fmt(r.close, 2) },
    { key: 'ret', label: '下期收益', align: 'right', render: r => <span className={trendClass(r.ret)}>{ratio(r.ret, 1, true)}</span> },
  ]
  return (
    <Card title={`分组股票 · ${top ? `前 ${top} 只` : `G${g}${data ? `（${rows.length} 只）` : ''}`}`} extra={data && (
      <div className="flex flex-wrap items-center gap-2">
        <Segmented value={top} onChange={setTop} options={[5, 10, 20].map(n => ({ value: n, label: `前${n}` }))} />
        <Segmented value={top ? 0 : g} onChange={v => { setTop(0); setGroup(v) }} options={Array.from({ length: G }, (_, k) => G - k).map(k => ({ value: k, label: `G${k}${k === G ? ' 最好' : k === 1 ? ' 最差' : ''}` }))} />
        <Button variant="ghost" className="h-8 px-2" aria-label="上一期" disabled={i < 0 || i >= data.dates.length - 1} onClick={() => go(data.dates[i + 1])}>‹</Button>
        <select className="field num h-8" aria-label="调仓日" value={data.date} onChange={e => go(e.target.value)}>{data.dates.map((d, k) => <option key={d} value={d}>{d}{k === 0 ? '（最新）' : ''}</option>)}</select>
        <Button variant="ghost" className="h-8 px-2" aria-label="下一期" disabled={i <= 0} onClick={() => go(data.dates[i - 1])}>›</Button>
      </div>
    )}>
      {err ? <ErrorBox error={err} /> : !data ? <Loading /> : (
        <div className={busy ? 'opacity-60' : ''}>
          <div className="mb-2 text-[12px] text-muted">
            {data.next_date
              ? <>{data.date} 收盘选出，持有到 {data.next_date}：{top ? `前 ${top} 只` : '本组'}平均 <b className={`num ${trendClass(mean(rows))}`}>{ratio(mean(rows), 2, true)}</b>，全部分组平均 <span className="num">{ratio(mean(data.rows), 2, true)}</span></>
              : <>{data.date} 收盘的最新名单，下期收益还没有产生</>}
            {!body.draft_expr && <>；<button className="cursor-pointer text-accent-text hover:underline" onClick={() => nav(`/backtest?factor=${body.factor}&direction=${body.direction ?? meta?.factors[String(body.factor)]?.better ?? 'high'}&universe=${body.universe}&top=${top || rows.length}`)}>用它做回测（每期买 {top || rows.length} 只）</button></>}
            {!top && rows.some(r => r.is_new) && <>；比上一期新进 {rows.filter(r => r.is_new).length} 只</>}
          </div>
          <DataTable key={`${data.date}-${g}-${top}`} cols={cols} rows={rows} maxHeight={480} onRowClick={r => nav(`/stock/${r.code}`)} />
        </div>
      )}
    </Card>
  )
}
