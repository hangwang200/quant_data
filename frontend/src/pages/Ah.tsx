import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button, Card, Empty, ErrorBox, Loading, PageHeader, Segmented, Stat } from '../components/ui'
import { Chart, axisStyle } from '../components/Chart'
import { DataTable, type Col } from '../components/DataTable'
import { TimeRange, windowIndex, type Win } from '../components/TimeRange'
import { useFetch, useStored } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { byMarket, isHk } from '../lib/market'
import { fmt, pct, shortCode, trendClass } from '../lib/format'
import type { Row } from '../lib/api'

interface Data { date: string | null; years: number; rows: Row[]; timeline: { dates: string[]; median: number[]; n: number[] } }

export default function Ah() {
  const nav = useNavigate()
  const c = useColors()
  const [years, setYears] = useStored<number>('ah_years', 3)
  const [win, setWin] = useStored<Win>('ah_win', { preset: '5Y' })
  const [q, setQ] = useState('')
  const [sel, setSel] = useState<Row | null>(null)
  const { data, error } = useFetch<Data>(`/api/ah/board?years=${years}`)
  const hist = useFetch<{ dates: string[]; values: number[] }>(sel ? `/api/ah/history/${sel.code}` : null)
  const rows = useMemo(() => {
    const k = q.trim().toLowerCase()
    return (data?.rows ?? []).filter(r => !k || [r.name, r.code, r.h_code, r.industry ?? ''].some(s => s.toLowerCase().includes(k)))
  }, [data, q])
  if (error) return <ErrorBox error={error} />
  if (!data) return <Loading />
  if (!data.date) return <><PageHeader eyebrow="AH Premium" title="AH 溢价" /><Card><Empty text="还没有数据，请先在「数据管理」运行 hk，或执行 python -m backend.cli hk" /></Card></>

  const t = data.timeline, [i0, i1] = windowIndex(t.dates, win)
  const dates = t.dates.slice(i0, i1), median = t.median.slice(i0, i1)
  const own = sel && hist.data ? new Map(hist.data.dates.map((d, i) => [d, hist.data!.values[i]])) : null
  const now = t.median[t.median.length - 1]
  const all = t.median.slice(-years * 243)
  const cols: Col[] = [
    { key: 'name', label: '公司', render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{shortCode(r.code)} / {shortCode(r.h_code)}.HK</div></div> },
    { key: 'industry', label: '行业', render: r => <span className="text-muted">{r.industry ?? '—'}</span> },
    { key: 'a_close', label: 'A 股(元)', align: 'right', render: r => fmt(r.a_close) },
    { key: 'h_close', label: 'H 股(港元)', align: 'right', render: r => fmt(r.h_close) },
    { key: 'h_cny', label: 'H 股折人民币', align: 'right', render: r => fmt(r.h_cny) },
    { key: 'premium', label: '溢价率', align: 'right', render: r => <b className={trendClass(r.premium)}>{pct(r.premium, 1, true)}</b> },
    { key: 'pctile', label: `近${years}年分位`, align: 'right', render: r => (r.pctile == null ? '—' : fmt(r.pctile, 0)) },
    { key: 'mean', label: `近${years}年均值`, align: 'right', render: r => pct(r.mean, 1, true) },
    { key: 'chg_20d', label: '20日变化', align: 'right', render: r => <span className={trendClass(r.chg_20d)}>{fmt(r.chg_20d, 1)}</span> },
    { key: 'pe_ttm', label: 'A 股 PE', align: 'right', render: r => fmt(r.pe_ttm, 1) },
    { key: 'dividend_yield', label: 'A 股股息率', align: 'right', render: r => pct(r.dividend_yield, 1) },
  ]
  return (
    <>
      <PageHeader eyebrow="AH Premium" title="AH 溢价" desc="溢价率 = A 股价 ÷（H 股价 × 港元汇率）− 1；为正表示 A 股比 H 股贵"
        right={<Button variant="ghost" onClick={() => nav('/analysis?tab=single&factor=ah_premium&universe=ah')}>作为因子分析</Button>} />
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="溢价率中位数" value={pct(now, 1, true)} sub={`${data.rows.length} 家 · ${data.date}`} />
        <Stat label={`中位数近 ${years} 年分位`} value={fmt(all.filter(v => v < now).length / all.length * 100, 0)} sub="越高说明 A 股整体越贵" />
        <Stat label="A 股更便宜的公司" value={String(data.rows.filter(r => r.premium < 0).length)} sub="溢价率为负" />
        <Stat label="溢价超过 100%" value={String(data.rows.filter(r => r.premium > 100).length)} sub="A 股价超过 H 股两倍" />
      </div>
      <Card title={sel ? `溢价率走势 · ${sel.name}` : '溢价率走势 · 全部 A+H 公司中位数'} extra={<TimeRange value={win} onChange={setWin} presets={['1Y', '3Y', '5Y', '10Y', 'ALL']} />}>
        <Chart height={300} option={{
          tooltip: { trigger: 'axis', valueFormatter: (v: any) => (typeof v === 'number' ? `${fmt(v, 1)}%` : '—') },
          xAxis: { type: 'category', data: dates, ...axisStyle(c), splitLine: { show: false } },
          yAxis: { type: 'value', scale: true, ...axisStyle(c), axisLabel: { formatter: '{value}%', color: c.faint, fontSize: 11 } },
          dataZoom: [{ type: 'inside' }],
          series: [
            { name: '全体中位数', type: 'line', data: median, showSymbol: false, lineStyle: { width: 1.6, color: own ? c.faint : c.accent }, itemStyle: { color: own ? c.faint : c.accent } },
            ...(own ? [{ name: sel!.name, type: 'line' as const, data: dates.map(d => own.get(d) ?? null), connectNulls: true, showSymbol: false, lineStyle: { width: 1.8, color: c.accent }, itemStyle: { color: c.accent } }] : []),
          ],
        }} />
        {sel && <div className="mt-2 flex gap-2"><Button variant="ghost" onClick={() => nav(`/stock/${byMarket({ cn: sel.code, hk: sel.h_code, us: sel.code })}`)}>打开{isHk ? 'H 股' : 'A 股'}个股看板</Button><Button variant="ghost" onClick={() => setSel(null)}>只看中位数</Button></div>}
      </Card>
      <Card className="mt-4" title={`A+H 公司 · ${rows.length} 家`} extra={<div className="flex flex-wrap items-center gap-2">
        <Segmented value={years} onChange={setYears} options={[1, 3, 5, 10].map(y => ({ value: y, label: `${y}年` }))} />
        <input className="field h-8 w-44 text-[13px]" placeholder="名称、代码或行业" value={q} onChange={e => setQ(e.target.value)} /></div>}>
        <DataTable cols={cols} rows={rows} initialSort={{ key: 'premium', desc: false }} onRowClick={setSel} pageSize={250} />
        <p className="mt-3 text-[12px] leading-relaxed text-faint">点击一行，在上方查看它的溢价率历史。名单为当前的 A+H 公司，不含已退市的。两地停牌、除息日不同时，个别日期会有跳动；H 股价取当日，若休市取最近 7 天内的收盘价。</p>
      </Card>
    </>
  )
}
