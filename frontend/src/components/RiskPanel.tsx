import { Card, Empty, Segmented } from './ui'
import { Chart, axisStyle } from './Chart'
import { useColors } from '../lib/theme'
import { fmt, ratio } from '../lib/format'
import { FactorDiag } from './FactorDiag'
import { Attribution } from './Attribution'
import type { Row } from '../lib/api'
import { useState } from 'react'

interface Episode {
  peak: string; trough: string; recover: string | null; depth: number
  fall_days: number; recover_days: number | null; total_days: number
}
interface Rolling { current: number; worst: number; p50: number; p75: number; p90: number; p95: number }
interface Tail { period: string; level: number; var: number | null; cvar: number | null; n: number; n_tail: number }
interface Profile {
  max_drawdown: number; worst_episode: Episode | null; longest_episode: Episode | null
  current_drawdown: number; current_days: number; underwater_ratio: number; deep_ratio: number
  top_episodes: Episode[]; rolling: { '6m': Rolling | null; '1y': Rolling | null }; tail: Tail[]
  downside_vol: number; annual_vol: number; sortino: number | null; calmar: number | null
}
export interface Risk {
  strategy: Profile; bench: Profile
  rolling_series: { dates: string[]; nav_6m: (number | null)[]; nav_1y: (number | null)[]; bench_6m: (number | null)[]; bench_1y: (number | null)[] }
  underwater_series: { dates: string[]; nav: (number | null)[]; bench: (number | null)[] }
  histogram: { centers: number[]; counts: number[] }
}

const pct = (v: number | null | undefined, d = 2) => (v == null ? '—' : ratio(v, d))
const days = (v: number | null | undefined) => (v == null ? '—' : `${v} 日`)

function Metric({ label, value, sub, down }: { label: string; value: string; sub?: string; down?: boolean }) {
  return (
    <div className="card px-4 py-3.5">
      <div className="text-[12px] text-muted">{label}</div>
      <div className={`num mt-1 text-[22px] font-semibold ${down ? 'text-down' : ''}`}>{value}</div>
      {sub && <div className="text-[11px] text-faint">{sub}</div>}
    </div>
  )
}

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <thead>
          <tr className="border-b border-line text-muted">
            {head.map((h, i) => <th key={h} className={`py-2 font-medium ${i ? 'pl-3 text-right' : 'text-left'}`}>{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, k) => (
            <tr key={k} className="border-b border-line last:border-0">
              {r.map((v, i) => <td key={i} className={`py-2 whitespace-nowrap ${i ? 'num pl-3 text-right' : ''}`}>{v}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 经验判断：用 1 年滚动最大回撤的中位数与最差值之比，区分偶发重创与常态性回撤 */
function diagnose(p: Profile) {
  const r = p.rolling['1y']
  if (!r || !r.worst) return null
  const k = r.p50 / r.worst
  const shape = k < 0.5 ? '偏「偶发重创」：多数时段的回撤明显浅于最差时段' : '偏「常态性深回撤」：一般时段的回撤已接近最差时段的一半以上'
  const long = p.longest_episode && p.longest_episode.total_days > 504 ? '；最长水下期超过 2 年，需警惕持续阴跌或长期不创新高' : ''
  return `${shape}（1 年滚动回撤中位数 ${pct(r.p50, 1)} ÷ 最差 ${pct(r.worst, 1)} = ${k.toFixed(2)}，分界 0.50）${long}。`
}

export function RiskMetrics({ risk }: { risk?: Risk }) {
  const c = useColors()
  const [win, setWin] = useState<'6m' | '1y'>('1y')
  if (!risk) return <Card><Empty text="这条历史回测保存时还没有风险数据，重新运行一次回测即可生成。" /></Card>
  const s = risk.strategy, b = risk.bench
  const worst = s.worst_episode, longest = s.longest_episode
  const yPct = { type: 'value' as const, ...axisStyle(c), axisLabel: { formatter: (v: number) => `${(v * 100).toFixed(0)}%`, color: c.faint, fontSize: 11 } }
  const line = (name: string, data: (number | null)[], color: string, area = false) => ({
    name, type: 'line' as const, data, showSymbol: false, lineStyle: { width: 1.4, color }, itemStyle: { color },
    ...(area && { areaStyle: { color, opacity: 0.15 } }),
  })
  const tip = { valueFormatter: (v: any) => (typeof v === 'number' ? `${(v * 100).toFixed(2)}%` : '—') }
  const daily = s.tail.filter(t => t.period === '单日')
  const { centers, counts } = risk.histogram
  const nearest = (v: number) => centers.reduce((best, x, i) => (Math.abs(x - v) < Math.abs(centers[best] - v) ? i : best), 0)
  const diag = diagnose(s)

  return (
    <div className="space-y-4">
      <p className="text-[12px] text-faint">按整个回测区间的日频净值计算；回撤、VaR、CVaR 以收益率表示（负数为亏损），天数为交易日。</p>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Metric label="最大回撤 MDD" value={pct(s.max_drawdown)} down sub={`基准 ${pct(b.max_drawdown)}`} />
        <Metric label="最大回撤修复期" value={worst ? (worst.recover ? days(worst.recover_days) : '尚未修复') : '—'}
          sub={worst ? `下跌 ${worst.fall_days} 日 · 水下共 ${worst.total_days} 日${worst.recover ? '' : '（至今）'}` : undefined} />
        <Metric label="最长水下期" value={days(longest?.total_days)} sub={longest ? `${longest.peak} → ${longest.recover ?? '至今未修复'}` : undefined} />
        <Metric label="当前回撤" value={pct(s.current_drawdown)} down={s.current_drawdown < 0} sub={`已在水下 ${s.current_days} 日 · 历史水下时间占比 ${pct(s.underwater_ratio, 0)}`} />
        <Metric label="下行波动率（年化）" value={pct(s.downside_vol)} sub={`总波动 ${pct(s.annual_vol, 1)} · 基准下行 ${pct(b.downside_vol, 1)}`} />
        <Metric label="Sortino 比率" value={fmt(s.sortino)} sub={`基准 ${fmt(b.sortino)}`} />
        <Metric label="Calmar 比率" value={fmt(s.calmar)} sub={`基准 ${fmt(b.calmar)}`} />
        <Metric label="回撤深于 10% 的时间" value={pct(s.deep_ratio, 1)} sub={`基准 ${pct(b.deep_ratio, 1)}`} />
      </div>

      <Card title="水下曲线（Underwater）">
        <Chart height={260} option={{
          legend: { data: ['策略', '基准'] }, tooltip: tip,
          xAxis: { type: 'category', data: risk.underwater_series.dates, ...axisStyle(c), splitLine: { show: false } },
          yAxis: yPct, dataZoom: [{ type: 'inside' }],
          series: [line('策略', risk.underwater_series.nav, c.down, true), line('基准', risk.underwater_series.bench, c.faint)],
        }} />
      </Card>

      <Card title="前 5 大回撤区间">
        <Table head={['前高日', '谷底日', '修复日', '深度', '下跌', '修复', '水下合计']}
          rows={s.top_episodes.map(e => [e.peak, e.trough, e.recover ?? '未修复', pct(e.depth), days(e.fall_days), days(e.recover_days), days(e.total_days)])} />
      </Card>

      <Card title="滚动最大回撤" extra={<Segmented value={win} onChange={setWin} options={[{ value: '6m', label: '近 6 个月' }, { value: '1y', label: '近 1 年' }]} />}>
        <Chart height={280} option={{
          legend: { data: ['策略', '基准'] }, tooltip: tip,
          xAxis: { type: 'category', data: risk.rolling_series.dates, ...axisStyle(c), splitLine: { show: false } },
          yAxis: yPct, dataZoom: [{ type: 'inside' }],
          series: [line('策略', risk.rolling_series[`nav_${win}`], c.accent, true), line('基准', risk.rolling_series[`bench_${win}`], c.faint)],
        }} />
        <div className="mt-3 text-[12px] font-medium text-muted">分位数回撤（所有滚动窗口的分布）</div>
        <Table head={['窗口', '当前', '中位数', '75% 分位', '90% 分位', '95% 分位', '最差']}
          rows={([['6m', '6 个月'], ['1y', '1 年']] as const).flatMap(([k, label]) => ([['策略', s], ['基准', b]] as const).map(([who, p]) => {
            const r = p.rolling[k]
            return [`${who} · ${label}`, pct(r?.current, 1), pct(r?.p50, 1), pct(r?.p75, 1), pct(r?.p90, 1), pct(r?.p95, 1), pct(r?.worst, 1)]
          }))} />
        <p className="mt-2 text-[11px] text-faint">95% 分位表示 95% 的窗口回撤浅于该值。</p>
        {diag && <p className="mt-2 text-[12px] text-muted">经验判断：{diag}</p>}
      </Card>

      <div className="space-y-4">
        <Card title="VaR / CVaR（历史模拟法）">
          <Table head={['周期 · 置信度', '策略 VaR', '策略 CVaR', '基准 VaR', '基准 CVaR', '尾部样本']}
            rows={s.tail.map((t, i) => [`${t.period} · ${t.level * 100}%`, pct(t.var), pct(t.cvar), pct(b.tail[i].var), pct(b.tail[i].cvar), `${t.n_tail} / ${t.n}`])} />
          <p className="mt-2 text-[11px] leading-relaxed text-faint">VaR：该置信度下单期亏损的分位阈值；CVaR（Expected Shortfall）：跌破阈值后的平均亏损。尾部样本很少时（如单月 99%）数值仅供参考。</p>
        </Card>
        <Card title="单日收益分布">
          <Chart height={280} option={{
            grid: { left: 8, right: 16, top: 40, bottom: 8, containLabel: true },
            xAxis: { type: 'category', data: centers.map(x => `${(x * 100).toFixed(1)}%`), ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', name: '天数', ...axisStyle(c) },
            series: [{
              type: 'bar', name: '天数', barCategoryGap: '10%', data: counts, itemStyle: { color: c.accent },
              markLine: centers.length ? {
                symbol: 'none', lineStyle: { color: c.down },
                data: daily.filter(t => t.var != null).map((t, i) => ({
                  xAxis: nearest(t.var!), label: { formatter: `VaR ${t.level * 100}%`, color: c.text, fontSize: 10, position: i ? 'end' : 'insideEndTop' },
                })),
              } : undefined,
            }],
          }} />
        </Card>
      </div>
    </div>
  )
}

/** 风险板块：风险指标 / 因子诊断 / 归因拆解。子页签切换时保留已算出的结果。 */
export function RiskPanel({ risk, runId, params }: { risk?: Risk; runId: string; params: Row }) {
  const [tab, setTab] = useState<'metrics' | 'factor' | 'attr'>('metrics')
  return (
    <div className="space-y-4">
      <Segmented value={tab} onChange={setTab} options={[{ value: 'metrics', label: '风险指标' }, { value: 'factor', label: '因子诊断' }, { value: 'attr', label: '归因拆解' }]} />
      {tab === 'metrics' && <RiskMetrics risk={risk} />}
      <div className={tab === 'factor' ? '' : 'hidden'}><FactorDiag params={params} /></div>
      <div className={tab === 'attr' ? '' : 'hidden'}><Attribution runId={runId} /></div>
    </div>
  )
}
