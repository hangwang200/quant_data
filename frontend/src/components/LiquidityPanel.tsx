import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { EChartsOption } from 'echarts'
import { Card, ErrorBox, Loading, Segmented, Stat } from './ui'
import { Chart, axisStyle } from './Chart'
import { DataTable, type Col } from './DataTable'
import type { Row } from '../lib/api'
import { useFetch } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { fmt, shortCode } from '../lib/format'

interface Sum {
  n: number; n_gap: number; n_has_debt: number; short_debt: number; cash_avail: number
  gap_total: number; net_gap: number; gap_notes_total: number
}
interface Data {
  report_date: string; periods: string[]; summary: Sum
  by_sector: (Sum & { sector: string })[]; trend: (Sum & { report_date: string })[]; rows: Row[]
}

const yi = (v: unknown) => (typeof v === 'number' ? fmt(v / 1e8, 2) : '—')

/** 流动性看板：一年内到期债务 vs 账上现金，缺口 = 有息短债 − (货币资金 + 交易性金融资产) */
export function LiquidityPanel() {
  const nav = useNavigate()
  const c = useColors()
  const ax = axisStyle(c)
  const [period, setPeriod] = useState('')
  const [sector, setSector] = useState('')
  const [universe, setUniverse] = useState<'all' | 'universe'>('all')
  const { data: sectors } = useFetch<string[]>('/api/financials/sectors')
  const qs = new URLSearchParams({ ...(period && { report_date: period }), ...(sector && { sector }),
    ...(universe === 'universe' && { universe_only: 'true' }), limit: '500' }).toString()
  const { data, error, loading } = useFetch<Data>(`/api/financials/liquidity?${qs}`)

  const trendOpt = useMemo<EChartsOption | null>(() => data && {
    grid: { left: 8, right: 8, top: 36, bottom: 4, containLabel: true },
    legend: { top: 0, textStyle: { color: c.text } },
    tooltip: { trigger: 'axis', valueFormatter: v => `${Number(v).toFixed(0)} 亿` },
    xAxis: { type: 'category', data: data.trend.map(t => t.report_date), ...ax },
    yAxis: { type: 'value', ...ax, name: '亿元', nameTextStyle: { color: c.text, fontSize: 11, align: 'left' } },
    series: [
      { name: '有息短债', type: 'bar', barMaxWidth: 28, data: data.trend.map(t => +(t.short_debt / 1e8).toFixed(0)), itemStyle: { color: c.series[4] } },
      { name: '可用现金', type: 'bar', barMaxWidth: 28, data: data.trend.map(t => +(t.cash_avail / 1e8).toFixed(0)), itemStyle: { color: c.series[0] } },
      { name: '缺口合计（仅缺口公司）', type: 'line', data: data.trend.map(t => +(t.gap_total / 1e8).toFixed(0)), itemStyle: { color: c.accent }, lineStyle: { width: 2 } },
    ],
  }, [data, c, ax])

  const sectorOpt = useMemo<EChartsOption | null>(() => {
    if (!data) return null
    const s = [...data.by_sector].reverse()
    return {
      grid: { left: 8, right: 56, top: 8, bottom: 4, containLabel: true },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: v => `${Number(v).toFixed(0)} 亿` },
      xAxis: { type: 'value', ...ax },
      yAxis: { type: 'category', data: s.map(x => `${x.sector}（${x.n_gap}/${x.n}）`), ...ax },
      series: [{ type: 'bar', barMaxWidth: 18, data: s.map(x => +(x.gap_total / 1e8).toFixed(0)), itemStyle: { color: c.accent, borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: 'right', color: c.text, fontSize: 11 } }],
    }
  }, [data, c, ax])

  const cols: Col[] = [
    { key: 'name', label: '股票', render: r => <span>{r.name}<span className="ml-1.5 text-[11px] text-faint">{shortCode(r.code)}</span></span> },
    { key: 'sector', label: '行业大类' },
    { key: 'short_debt', label: '有息短债(亿)', align: 'right', render: r => yi(r.short_debt) },
    { key: 'cash_avail', label: '可用现金(亿)', align: 'right', render: r => yi(r.cash_avail) },
    { key: 'gap', label: '缺口(亿)', align: 'right', render: r => <span className="text-down font-medium">{yi(r.gap)}</span> },
    { key: 'cover', label: '覆盖倍数', align: 'right', render: r => (r.cover == null ? '—' : fmt(r.cover, 2)) },
    { key: 'gap_notes', label: '含票据缺口(亿)', align: 'right', render: r => yi(r.gap_notes) },
    { key: 'short_loan', label: '短期借款', align: 'right', render: r => yi(r.short_loan) },
    { key: 'due_1y', label: '一年内到期非流动负债', align: 'right', render: r => yi(r.due_1y) },
    { key: 'short_bond', label: '短期债券', align: 'right', render: r => yi(r.short_bond) },
    { key: 'op_cash_net', label: '经营现金流(累计)', align: 'right', render: r => yi(r.op_cash_net) },
  ]
  const s = data?.summary

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <select className="field" value={period} onChange={e => setPeriod(e.target.value)} title="报告期">
          <option value="">最新报告期</option>
          {data?.periods.map(p => <option key={p} value={p}>{p}</option>)}
        </select>
        <select className="field" value={sector} onChange={e => setSector(e.target.value)} title="行业大类">
          <option value="">全部行业（不含金融）</option>
          {sectors?.filter(x => x !== '金融').map(x => <option key={x} value={x}>{x}</option>)}
        </select>
        <Segmented value={universe} onChange={setUniverse} options={[{ value: 'all', label: '全部上市公司' }, { value: 'universe', label: '仅股票池' }]} />
        {data && <span className="text-[13px] text-muted">报告期 {data.report_date}</span>}
      </div>
      <p className="mb-4 text-[13px] text-muted">
        有息短债 = 短期借款 + 一年内到期的非流动负债 + 应付短期债券；可用现金 = 货币资金 + 交易性金融资产；缺口 = 有息短债 − 可用现金（为正表示账面现金不够还）。
        含票据缺口再加上应付票据。局限：货币资金含受限资金（库内无受限金额）；一年内到期的非流动负债含租赁负债；未计经营现金流入和未用授信，缺口为正不等于违约，电力、地产、基建类公司习惯滚动续借。金融行业不参与。
      </p>
      {error && <ErrorBox error={error} />}
      {loading || !data || !s ? <Loading text="计算流动性缺口…" /> : <>
        <div className="mb-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
          <Stat label="有缺口的公司" value={`${s.n_gap} / ${s.n}`} sub={`占 ${fmt(s.n_gap / s.n * 100, 1)}%；其中有短债的 ${s.n_has_debt} 家`} />
          <Stat label="缺口合计（亿）" tone="down" value={yi(s.gap_total)} sub={`含票据口径 ${yi(s.gap_notes_total)} 亿；只加总缺口公司`} />
          <Stat label="有息短债合计（亿）" value={yi(s.short_debt)} />
          <Stat label="可用现金合计（亿）" value={yi(s.cash_avail)} sub={`整体净额 ${yi(-s.net_gap)} 亿（现金 − 短债）`} />
        </div>
        <div className="mb-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Card title="近 8 期趋势（亿元）">{trendOpt && <Chart option={trendOpt} height={260} />}</Card>
          <Card title="行业缺口合计（亿元，括号为 缺口家数/总数）">{sectorOpt && <Chart option={sectorOpt} height={260} />}</Card>
        </div>
        <Card title={`缺口排行（前 ${data.rows.length} 家，按缺口金额）`} pad={false}>
          <DataTable cols={cols} rows={data.rows} initialSort={{ key: 'gap', desc: true }} onRowClick={r => nav(`/stock/${r.code}`)} />
        </Card>
      </>}
    </>
  )
}
