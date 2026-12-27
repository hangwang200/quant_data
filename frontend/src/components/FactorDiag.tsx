import { useState } from 'react'
import { Button, Card, Empty, ErrorBox, Field, Loading, Segmented } from './ui'
import { Chart, axisStyle } from './Chart'
import { FactorSelect } from './FactorSelect'
import { api, type Row } from '../lib/api'
import { useMeta } from '../lib/meta'
import { isCn } from '../lib/market'
import { useColors } from '../lib/theme'
import { fmt, isNum, ratio } from '../lib/format'

interface Variant {
  key: string; label: string
  stats: Record<string, any>
  ic: { dates: string[]; values: (number | null)[]; cum: (number | null)[]; ma12: (number | null)[] }
  quantiles: { dates: string[]; nav: Record<string, (number | null)[]>; long_short: (number | null)[]; universe: (number | null)[]; annual: (number | null)[] }
  style_corr: (number | null)[]
  sector_corr: { years: number[]; sectors: string[]; matrix: (number | null)[][]; mean: (number | null)[] }
}
interface Diag { factor: string; label: string; groups: number; styles: string[]; variants: Variant[] }

function Heatmap({ x, y, cells, height }: { x: string[]; y: string[]; cells: (number | null)[][]; height: number }) {
  const c = useColors()
  const data = cells.flatMap((row, i) => row.map((v, j) => [j, i, v == null ? null : +v.toFixed(2)]))
  const max = Math.max(0.1, ...data.map(d => Math.abs((d[2] as number) ?? 0)))
  return (
    <Chart height={height} option={{
      tooltip: { trigger: 'item', formatter: (p: any) => `${y[p.value[1]]} × ${x[p.value[0]]}<br/><b>${p.value[2] ?? '—'}</b>` },
      grid: { left: 8, right: 8, top: 8, bottom: 44, containLabel: true },
      xAxis: { type: 'category', data: x, ...axisStyle(c), splitLine: { show: false }, axisLabel: { color: c.muted, fontSize: 11, interval: 0, rotate: x.length > 9 ? 40 : 0 } },
      yAxis: { type: 'category', data: y, inverse: true, ...axisStyle(c), splitLine: { show: false }, axisLabel: { color: c.muted, fontSize: 11 } },
      visualMap: { min: -max, max, calculable: false, orient: 'horizontal', left: 'center', bottom: 0, itemHeight: 120, itemWidth: 10,
        precision: 2, inRange: { color: [c.down, c.surface2, c.up] }, textStyle: { color: c.faint, fontSize: 11 } },
      series: [{ type: 'heatmap', data, label: { show: true, fontSize: 9, color: c.text }, itemStyle: { borderColor: c.surface, borderWidth: 2, borderRadius: 3 } }],
    }} />
  )
}

function Report({ d }: { d: Diag }) {
  const c = useColors()
  const [key, setKey] = useState('raw')
  const v = d.variants.find(x => x.key === key)!
  const G = d.groups
  const names = Object.keys(v.quantiles.nav)
  const shade = (i: number) => { const t = i / (G - 1); return `hsl(229 ${c.mode === 'dark' ? 85 : 66}% ${c.mode === 'dark' ? 38 + t * 40 : 82 - t * 50}%)` }
  const line = (name: string, data: (number | null)[], color: string, width = 1.5, dashed = false) => ({
    name, type: 'line' as const, data, showSymbol: false, lineStyle: { width, color, type: dashed ? 'dashed' as const : 'solid' as const }, itemStyle: { color },
  })
  const cat = (dates: string[]) => ({ type: 'category' as const, data: dates, ...axisStyle(c), splitLine: { show: false } })
  const num = { valueFormatter: (x: any) => (isNum(x) ? x.toFixed(3) : '—') }
  const rows: [string, (s: Record<string, any>) => string][] = [
    ['Rank IC 均值', s => fmt(s.ic_mean, 4)], ['年化 ICIR', s => fmt(s.ir_annual, 2)], ['t 值', s => fmt(s.t_stat, 2)],
    ['IC>0 占比', s => ratio(s.ic_positive, 1)], ...(isCn
      ? [[`G${G} 年化`, s => ratio(s.top_annual, 2)], [`G${G} 夏普`, s => fmt(s.top_sharpe, 2)], [`G${G} 最大回撤`, s => ratio(s.top_max_drawdown, 1)]] as [string, (s: Record<string, any>) => string][]
      : [['多空年化', s => ratio(s.ls_annual, 2)], ['多空夏普', s => fmt(s.ls_sharpe, 2)], ['多空最大回撤', s => ratio(s.ls_max_drawdown, 1)]] as [string, (s: Record<string, any>) => string][]),
    [`G${G} 超额(vs 池内等权)`, s => ratio(s.top_excess, 2)],
    ['单调性', s => fmt(s.monotonicity, 2)], [`G${G} 换手`, s => ratio(s.top_turnover, 0)],
  ]
  return (
    <div className="space-y-4">
      <Card title={`中性化对比 · ${d.label}`} extra={<span className="text-[12px] text-faint">{v.stats.start} ~ {v.stats.end} · {v.stats.periods} 期</span>}>
        <div className="overflow-x-auto">
          <table className="w-full text-[12px]">
            <thead><tr className="border-b border-line text-muted"><th className="py-2 text-left font-medium">指标</th>
              {d.variants.map(x => <th key={x.key} className="py-2 pl-3 text-right font-medium">{x.label}</th>)}</tr></thead>
            <tbody>{rows.map(([label, f]) => (
              <tr key={label} className="border-b border-line last:border-0"><td className="py-1.5">{label}</td>
                {d.variants.map(x => <td key={x.key} className="num py-1.5 pl-3 text-right">{f(x.stats)}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title={isCn ? `G${G} 净值对比` : '多空净值对比'}>
          <Chart height={280} option={{
            legend: { data: d.variants.map(x => x.label) }, tooltip: num, grid: { left: 8, right: 16, top: 52, bottom: 8, containLabel: true },
            xAxis: cat(v.quantiles.dates), yAxis: { type: 'value', scale: true, ...axisStyle(c) },
            series: d.variants.map((x, i) => line(x.label, isCn ? x.quantiles.nav[`G${G}`] : x.quantiles.long_short, c.series[i % c.series.length])),
          }} />
        </Card>
        <Card title="累计 IC 对比">
          <Chart height={280} option={{
            legend: { data: d.variants.map(x => x.label) }, tooltip: num, grid: { left: 8, right: 16, top: 52, bottom: 8, containLabel: true },
            xAxis: cat(v.ic.dates), yAxis: { type: 'value', ...axisStyle(c) },
            series: d.variants.map((x, i) => line(x.label, x.ic.cum, c.series[i % c.series.length])),
          }} />
        </Card>
      </div>

      <div className="flex items-center gap-2 text-[12px] text-muted">
        下方明细版本：<Segmented value={key} onChange={setKey} options={d.variants.map(x => ({ value: x.key, label: x.label }))} />
      </div>

      <Card title={`分层收益 · ${G} 组`} extra={<span className="text-[12px] text-faint">G1 最差 → G{G} 最好 · 等权 · 不计成本</span>}>
        <Chart height={320} option={{
          legend: { data: [...names, ...(isCn ? [] : ['多空']), '池内等权'] }, tooltip: num, xAxis: cat(v.quantiles.dates),
          yAxis: { type: 'value', scale: true, ...axisStyle(c) }, dataZoom: [{ type: 'inside' }],
          series: [...names.map((g, i) => line(g, v.quantiles.nav[g], shade(i))),
            ...(isCn ? [] : [line('多空', v.quantiles.long_short, c.series[1], 2, true)]), line('池内等权', v.quantiles.universe, c.faint, 1.2)],
        }} />
        <Chart height={200} option={{
          xAxis: cat(names), yAxis: { type: 'value', ...axisStyle(c), name: '年化收益（%）', nameTextStyle: { color: c.faint, fontSize: 11, align: 'left' } },
          tooltip: { trigger: 'item', valueFormatter: (x: any) => (isNum(x) ? `${x.toFixed(2)}%` : '—') },
          series: [{ type: 'bar', name: '年化', barMaxWidth: 36,
            data: v.quantiles.annual.map((a, i) => ({ value: a == null ? null : +(a * 100).toFixed(2), itemStyle: { color: shade(i), borderRadius: 4 } })),
            label: { show: true, position: 'top', color: c.muted, fontSize: 11, formatter: (p: any) => `${p.value}%` } }],
        }} />
      </Card>

      <Card title="IC / IR 序列" extra={<span className="text-[12px] text-faint">滚动 IR = 近 12 期 IC 均值 ÷ 标准差</span>}>
        <Chart height={300} option={{
          legend: { data: ['单期 IC', '12 期均值', '滚动 IR'] }, tooltip: num, grid: { left: 8, right: 16, top: 56, bottom: 8, containLabel: true }, xAxis: cat(v.ic.dates), dataZoom: [{ type: 'inside' }],
          yAxis: [{ type: 'value', name: 'IC', ...axisStyle(c) }, { type: 'value', name: 'IR', ...axisStyle(c), splitLine: { show: false } }],
          series: [
            { name: '单期 IC', type: 'bar', barMaxWidth: 6, itemStyle: { color: c.accent, opacity: 0.55 }, data: v.ic.values },
            line('12 期均值', v.ic.ma12, c.text, 2),
            { ...line('滚动 IR', rollingIr(v.ic.values, 12), c.series[1], 1.5), yAxisIndex: 1 },
          ],
        }} />
      </Card>

      <Card title="风格相关性热力图" extra={<span className="text-[12px] text-faint">截面秩相关的时间均值 · 因子已按方向调整</span>}>
        <Heatmap x={d.styles} y={d.variants.map(x => x.label)} cells={d.variants.map(x => x.style_corr)} height={230} />
      </Card>
      <Card title={`行业相关性热力图 · ${v.label}`} extra={<span className="text-[12px] text-faint">因子值与行业哑变量的相关系数（年均）</span>}>
        <Heatmap x={v.sector_corr.years.map(String)} y={v.sector_corr.sectors} cells={v.sector_corr.matrix} height={v.sector_corr.sectors.length * 28 + 90} />
      </Card>
    </div>
  )
}

function rollingIr(values: (number | null)[], n: number) {
  return values.map((_, i) => {
    const w = values.slice(Math.max(0, i - n + 1), i + 1).filter(isNum) as number[]
    if (w.length < n) return null
    const m = w.reduce((a, b) => a + b, 0) / w.length
    const sd = Math.sqrt(w.reduce((a, b) => a + (b - m) ** 2, 0) / (w.length - 1))
    return sd ? +(m / sd).toFixed(3) : null
  })
}

/** 单因子诊断：默认沿用当前回测的股票池、起始日期、频率与过滤条件 */
export function FactorDiag({ params }: { params: Row }) {
  const { meta } = useMeta()
  const first = params.factors?.[0]
  const [factor, setFactor] = useState<string>(first?.name ?? 'ep')
  const [groups, setGroups] = useState(5)
  const [res, setRes] = useState<Diag | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true); setErr(null)
    try {
      setRes(await api.post<Diag>('/api/analysis/diagnose', {
        factor, groups, direction: params.factors?.find((f: Row) => f.name === factor)?.direction ?? null,
        universe: params.universe ?? 'all', start: params.start, end: params.end ?? null, freq: params.freq ?? 'M',
        pool_id: params.pool_id ?? null, expr: params.expr ?? null, min_amount: params.min_amount ?? 0,
      }))
    } catch (e) { setErr((e as Error).message); setRes(null) } finally { setBusy(false) }
  }
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="诊断因子" className="w-[220px]"><FactorSelect value={factor} onChange={setFactor} /></Field>
          <Field label="分组数" className="w-[90px]"><input className="field num" type="number" min={2} max={10} value={groups} onChange={e => setGroups(+e.target.value)} /></Field>
          <Button onClick={run} disabled={busy || !meta}>{busy ? '诊断中…' : '一键诊断'}</Button>
          <span className="text-[12px] text-faint">沿用本次回测的股票池、起始日期、调仓频率与过滤条件</span>
        </div>
      </Card>
      {err && <ErrorBox error={err} />}
      {busy ? <Card><Loading text="计算四种中性化版本（约 1 分钟，之后有缓存）…" /></Card>
        : res ? <Report d={res} /> : !err && <Card><Empty text="选择因子后点击「一键诊断」" /></Card>}
    </div>
  )
}
