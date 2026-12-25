import { useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, Segmented, Stat, cx } from '../components/ui'
import { Chart, axisStyle } from '../components/Chart'
import { DataTable, type Col } from '../components/DataTable'
import type { Row } from '../lib/api'
import { useFetch } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { fmt, pct, shortCode, trendClass } from '../lib/format'

interface Bond {
  code: string; name: string; stock_code: string; stock_name: string; price: number; pct_chg: number | null
  conv_value: number; premium: number; pure_value: number | null; pure_premium: number | null
  dual_low: number; dual_rank: number; years_left: number | null; size_left: number | null; rating: string | null
  redeem_status: string | null; count_text: string | null; maturity: string | null
  risk: string[]; note: string[]; in: string[]
}
interface Strat {
  key: string; label: string; desc: string; avg_n: number; ann: number; vol: number; ret_vol: number | null; mdd: number
  win: number; n_periods: number; years: Record<string, number>; nav: [string, number][]
}
interface Data {
  current: { rows: Bond[]; asof: string; n: number; n_risk: number; median_price: number; median_premium: number }
  backtest: { strategies: Strat[]; start: string; end: string; n_bucket_months: number; buckets: { label: string; month_ret: number; win: number }[] }
  strategies: { key: string; label: string; desc: string }[]
}

export default function CbBoard() {
  const { data, error, loading } = useFetch<Data>('/api/cb/board')
  const [strat, setStrat] = useState('dual_low')
  const [hideRisk, setHideRisk] = useState(true)
  const [q, setQ] = useState('')
  const c = useColors()
  const ax = axisStyle(c)

  const labels = useMemo(() => Object.fromEntries((data?.strategies ?? []).map(s => [s.key, s.label])), [data])
  const rows = useMemo(() => (data?.current.rows ?? []).filter(r =>
    (strat === 'all' || r.in.includes(strat)) && (!hideRisk || strat !== 'all' || !r.risk.length)
    && (!q || r.code.includes(q) || r.name.includes(q) || r.stock_name.includes(q))), [data, strat, hideRisk, q])

  const years = useMemo(() => [...new Set((data?.backtest.strategies ?? []).flatMap(s => Object.keys(s.years)))].sort(), [data])
  const navOption: EChartsOption | null = data && {
    legend: { left: 'center', right: 'auto' },
    tooltip: { trigger: 'axis' },
    grid: { left: 8, right: 8, top: 40, bottom: 4, containLabel: true },
    xAxis: { type: 'category', data: data.backtest.strategies[0].nav.map(x => x[0]), ...ax },
    yAxis: { type: 'value', scale: true, ...ax },
    series: data.backtest.strategies.map((s, i) => ({
      name: s.label, type: 'line', showSymbol: false, lineStyle: { width: s.key === 'all' ? 1.5 : 2, type: s.key === 'all' ? 'dashed' : 'solid' },
      itemStyle: { color: s.key === 'all' ? c.muted : c.series[i % c.series.length] }, data: s.nav.map(x => x[1]),
    })),
  }

  const cols: Col[] = [
    { key: 'name', label: '转债', render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{r.code}</div></div> },
    { key: 'stock_name', label: '正股', render: r => <div><div>{r.stock_name}</div><div className="text-[11px] text-faint">{shortCode(r.stock_code)}</div></div> },
    { key: 'price', label: '现价', align: 'right', render: r => <b>{fmt(r.price, 2)}</b> },
    { key: 'pct_chg', label: '涨跌', align: 'right', render: r => <span className={trendClass(r.pct_chg)}>{pct(r.pct_chg, 2, true)}</span> },
    { key: 'dual_low', label: '双低', align: 'right', render: r => <span title={`全市场第 ${r.dual_rank} 名`}>{fmt(r.dual_low, 1)}</span> },
    { key: 'premium', label: '转股溢价率', align: 'right', render: r => pct(r.premium, 1) },
    { key: 'conv_value', label: '转股价值', align: 'right', render: r => fmt(r.conv_value, 1) },
    { key: 'pure_premium', label: '纯债溢价率', align: 'right', render: r => <span title={`纯债价值 ${fmt(r.pure_value, 1)}`}>{pct(r.pure_premium, 1)}</span> },
    { key: 'years_left', label: '剩余年限', align: 'right', render: r => fmt(r.years_left, 2) },
    { key: 'size_left', label: '剩余规模(亿)', align: 'right', render: r => fmt(r.size_left, 2) },
    { key: 'rating', label: '评级', render: r => r.rating ?? '—' },
    { key: 'count_text', label: '强赎进度', sortable: false, render: r => (
      <span className="text-[12px] text-muted" title={r.count_text ?? ''}>{r.redeem_status || r.count_text?.split(' ')[0] || '—'}</span>) },
    { key: 'risk', label: '风险提示', sortable: false, render: r => (
      <span className="flex flex-wrap gap-1">{r.risk.map((t: string) => <Badge key={t} tone="up">{t}</Badge>)}{r.note.map((t: string) => <Badge key={t} tone="warn">{t}</Badge>)}</span>) },
    { key: 'in', label: '命中规则', sortable: false, render: r => (
      <span className="flex flex-wrap gap-1">{r.in.map((k: string) => <Badge key={k} tone="accent">{labels[k]}</Badge>)}</span>) },
  ]

  const best = data && [...data.backtest.strategies].filter(s => s.key !== 'all').sort((a, b) => b.ann - a.ann)[0]
  const bench = data?.backtest.strategies.find(s => s.key === 'all')

  return (
    <>
      <PageHeader eyebrow="Convertible Bonds" title="可转债看板" desc="全市场转债筛选：双低、低溢价、债底保护，并用历史数据检验这些规则" />
      {error && <ErrorBox error={error} />}
      {loading && <Loading text="首次打开要回放 2017 年以来的月度调仓，约十几秒…" />}
      {data && <>
        <p className="mb-4 text-[13px] text-muted">
          价格估值截至 {data.current.asof}，强赎状态来自集思录。下面的回测只含价格涨跌（不含票息、不计成本），
          每月末按规则选 20 只等权持有，次日收盘成交；样本 {data.backtest.start} 至 {data.backtest.end}，包含已退市转债。
          历史表现不代表未来，规则只是筛选线索，不构成投资建议。
        </p>
        <div className="mb-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
          <Stat label="在市转债" value={data.current.n} sub="含临近到期和已公告强赎的" />
          <Stat label="价格中位数" value={fmt(data.current.median_price, 1)} sub={`转股溢价率中位 ${fmt(data.current.median_premium, 1)}%`} />
          <Stat label="带风险提示" value={data.current.n_risk} sub="已公告/接近强赎、正股 ST、低评级、临近到期" />
          <Stat label={`历史最好：${best?.label}`} value={`年化 ${fmt(best?.ann, 1)}%`} sub={`全部转债等权 ${fmt(bench?.ann, 1)}%`} tone="up" />
        </div>

        <div className="mb-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Card title="选券规则的历史表现" pad={false}>
            <DataTable rowKey="key" maxHeight={340} rows={data.backtest.strategies} cols={[
              { key: 'label', label: '规则', sortable: false, render: r => <span title={r.desc}>{r.label}</span> },
              { key: 'ann', label: '年化', align: 'right', sortable: false, render: r => <b className={trendClass(r.ann)}>{pct(r.ann, 1, true)}</b> },
              { key: 'vol', label: '波动', align: 'right', sortable: false, render: r => pct(r.vol, 1) },
              { key: 'ret_vol', label: '收益/波动', align: 'right', sortable: false, render: r => fmt(r.ret_vol, 2) },
              { key: 'mdd', label: '最大回撤', align: 'right', sortable: false, render: r => pct(r.mdd, 1) },
              { key: 'win', label: '月胜率', align: 'right', sortable: false, render: r => pct(r.win, 0) },
            ]} />
            <p className="px-5 py-3 text-[12px] leading-relaxed text-muted">
              回撤按月末净值算，会低估真实回撤；债券实际可交易规模有限，20 只等权的冲击成本未计。
            </p>
          </Card>
          <Card title="净值（起点 = 1）">
            {navOption && <Chart option={navOption} height={300} />}
          </Card>
        </div>

        <Card className="mb-4" title="分年收益（%）：规则是否只靠某几年" pad={false}>
          <DataTable rowKey="key" maxHeight={300} rows={data.backtest.strategies} cols={[
            { key: 'label', label: '规则', sortable: false },
            ...years.map(y => ({ key: y, label: y, align: 'right' as const, sortable: false,
              render: (r: Row) => <span className={trendClass(r.years[y])}>{r.years[y] == null ? '—' : fmt(r.years[y], 1)}</span> })),
          ]} />
          <p className="px-5 py-3 text-[12px] text-muted">2018、2026 为不完整年份（2018 从 3 月起，2026 至 12 月 23 日）。</p>
        </Card>

        <Card className="mb-4" title="双低分五组：下个月平均涨跌" pad={false}>
          <DataTable rowKey="label" maxHeight={260} rows={data.backtest.buckets} cols={[
            { key: 'label', label: '分组（价格+溢价率）', sortable: false },
            { key: 'month_ret', label: '次月平均涨跌', align: 'right', sortable: false, render: r => <b className={trendClass(r.month_ret)}>{pct(r.month_ret, 2, true)}</b> },
            { key: 'win', label: '上涨月份占比', align: 'right', sortable: false, render: r => pct(r.win, 0) },
          ]} />
          <p className="px-5 py-3 text-[12px] text-muted">共 {data.backtest.n_bucket_months} 个月。如果双低真的有效，第 1 组应明显好于第 5 组；看不出差异就说明这条规则没有增量。</p>
        </Card>

        <div className="mb-3 flex flex-wrap items-center gap-2">
          <Segmented value={strat} onChange={setStrat} options={[...data.strategies.map(s => ({ value: s.key, label: s.label })), { value: 'all', label: '全部' }]} />
          {strat === 'all' && (
            <button onClick={() => setHideRisk(h => !h)} aria-pressed={hideRisk}
              className={cx('h-8 cursor-pointer rounded-lg border px-3 text-[12px] font-medium',
                hideRisk ? 'border-accent bg-accent-soft text-accent-text' : 'border-line text-muted hover:bg-surface-2')}>隐藏有风险提示的</button>)}
          <input className="field" placeholder="代码 / 转债 / 正股" value={q} onChange={e => setQ(e.target.value)} />
        </div>
        <p className="mb-3 text-[12px] text-faint">
          {strat === 'all' ? '全部在市转债。' : `${data.strategies.find(s => s.key === strat)?.desc}。`}
          入选规则时已先排除：价格不在 80–150、剩余期限不足半年、已公告或接近强赎（15 个交易日中已有 10 天以上达标）、已定最后交易日、正股 ST、评级低于 A+。
        </p>
        <Card title={`转债列表（${rows.length}）`} pad={false}>
          {rows.length ? <DataTable cols={cols} rows={rows} initialSort={{ key: strat === 'all' ? 'dual_low' : 'dual_low', desc: false }} />
            : <Empty text="没有符合条件的转债" />}
        </Card>
      </>}
    </>
  )
}
