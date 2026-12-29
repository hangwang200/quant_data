import { useState } from 'react'
import { Card, Segmented } from './ui'
import { TimeRange, windowBounds, type Win } from './TimeRange'
import { Chart, axisStyle } from './Chart'
import { useStored } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { fmt } from '../lib/format'

export interface Band { dates: string[]; values: number[]; mean: number; std: number; current: number; percentile: number }
type Metric = 'pe_ttm' | 'pb'

/** 上下线取法：均值 ± kσ，或窗口内的 p% / (100−p)% 分位 */
type LineKey = 's1' | 's2' | 'p25' | 'p10' | 'p5' | 'p1' | 'custom'
interface Line { key: LineKey; p: number }
const LINES: { value: LineKey; label: string }[] = [
  { value: 's1', label: '±1σ' }, { value: 's2', label: '±2σ' }, { value: 'p25', label: 'P25/75' }, { value: 'p10', label: 'P10/90' },
  { value: 'p5', label: 'P5/95' }, { value: 'p1', label: 'P1/99' }, { value: 'custom', label: '自定义' },
]

/** 线性插值分位数，sorted 为升序，q ∈ [0, 1] */
function quantile(sorted: number[], q: number) {
  const x = (sorted.length - 1) * q, i = Math.floor(x)
  return sorted[i] + (sorted[Math.min(i + 1, sorted.length - 1)] - sorted[i]) * (x - i)
}

/** 只用窗口内数据计算当前分位和上、中、下三条线 */
function channel(band: Band, win: Win, line: Line) {
  const [a, b] = windowBounds(win, band.dates[band.dates.length - 1])
  const idx = band.dates.map((d, i) => [d, i] as const).filter(([d]) => d >= a && d <= b).map(([, i]) => i)
  if (idx.length < 2) return null
  const dates = idx.map(i => band.dates[i]), values = idx.map(i => band.values[i])
  const current = values[values.length - 1]
  const percentile = (values.filter(v => v < current).length / values.length) * 100
  const base = { dates, values, current, percentile }
  if (line.key === 's1' || line.key === 's2') {
    const k = line.key === 's1' ? 1 : 2
    const mean = values.reduce((x, y) => x + y, 0) / values.length
    const std = Math.sqrt(values.reduce((x, y) => x + (y - mean) ** 2, 0) / (values.length - 1))
    return { ...base, hi: mean + k * std, mid: mean, lo: Math.max(mean - k * std, 0), names: [`+${k}σ`, '均值', `-${k}σ`] }
  }
  const p = line.key === 'custom' ? line.p : +line.key.slice(1)
  const s = [...values].sort((x, y) => x - y)
  return { ...base, hi: quantile(s, 1 - p / 100), mid: quantile(s, 0.5), lo: quantile(s, p / 100), names: [`${+(100 - p).toFixed(2)}% 分位`, '中位数', `${p}% 分位`] }
}

export function ValuationCard({ valuation }: { valuation: Partial<Record<Metric, Band>> }) {
  const c = useColors()
  const [metric, setMetric] = useState<Metric>('pe_ttm')
  const [win, setWin] = useStored<Win>('stock_val_win', { preset: '5Y' })
  const [line, setLine] = useStored<Line>('stock_val_line', { key: 's1', p: 5 })
  const [draft, setDraft] = useState(String(line.p))
  const bad = !(+draft > 0 && +draft < 50)
  const label = metric === 'pb' ? 'PB' : 'PE(TTM)'
  const band = valuation[metric]
  const ch = band?.dates.length ? channel(band, win, line) : null
  const flat = (v: number, color: string, name: string) => ({
    name, type: 'line' as const, data: ch!.dates.map(() => +v.toFixed(2)), showSymbol: false,
    lineStyle: { type: 'dashed' as const, width: 1.4, color }, itemStyle: { color },
  })
  return (
    <Card className="mt-4" title="估值通道" extra={<Segmented value={metric} onChange={setMetric} options={[{ value: 'pe_ttm', label: 'PE(TTM)' }, { value: 'pb', label: 'PB' }]} />}>
      <div className="mb-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-muted">
        <div className="flex flex-wrap items-center gap-2">时间段<TimeRange value={win} onChange={setWin} presets={['1Y', '3Y', '5Y', '10Y', 'ALL']} /></div>
        <div className="flex flex-wrap items-center gap-2">
          上下线<Segmented value={line.key} onChange={key => setLine({ ...line, key })} options={LINES} />
          {line.key === 'custom' && (
            <label className="flex items-center gap-1.5">两端各
              <input className="field num h-7 w-16 px-2 text-[12px]" inputMode="decimal" value={draft} aria-invalid={bad}
                onChange={e => { setDraft(e.target.value); const p = +e.target.value; if (p > 0 && p < 50) setLine({ key: 'custom', p }) }} />%
              {bad && <span className="text-up">须在 0–50 之间</span>}
            </label>
          )}
        </div>
      </div>
      {!ch ? <div className="py-16 text-center text-faint">时间段内无有效估值数据（亏损、缺少财报或时间段过短）</div> : (
        <div className="grid gap-6 xl:grid-cols-[1.8fr_1fr]">
          <Chart height={320} option={{
            grid: { left: 8, right: 36, top: 36, bottom: 8, containLabel: true },
            xAxis: { type: 'category', data: ch.dates, ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', scale: true, ...axisStyle(c) },
            dataZoom: [{ type: 'inside' }],
            series: [
              { name: label, type: 'line', data: ch.values, showSymbol: false, lineStyle: { width: 1.6, color: c.accent }, itemStyle: { color: c.accent } },
              flat(ch.hi, c.up, ch.names[0]), flat(ch.mid, c.warn, ch.names[1]), flat(ch.lo, c.down, ch.names[2]),
            ],
          }} />
          <div className="space-y-4">
            <div>
              <div className="text-[12px] text-muted">当前 {label} 处于所选时间段内</div>
              <div className="num text-[34px] font-bold">{ch.percentile.toFixed(0)}<span className="text-[16px] text-muted"> 分位</span></div>
              <div className="mt-2 h-2 rounded-full bg-gradient-to-r from-down via-warn to-up opacity-80">
                <div className="relative h-2" style={{ width: `${ch.percentile}%` }}>
                  <span className="absolute -right-1.5 -top-1 h-4 w-3 rounded-sm border-2 border-surface bg-text" />
                </div>
              </div>
            </div>
            <dl className="grid grid-cols-2 gap-3 text-[13px]">
              <div><dt className="text-muted">当前值</dt><dd className="num font-semibold">{fmt(ch.current)}</dd></div>
              <div><dt className="text-muted">{ch.names[1]}</dt><dd className="num font-semibold">{fmt(ch.mid)}</dd></div>
              <div><dt className="text-muted">上线（{ch.names[0]}）</dt><dd className="num font-semibold text-up">{fmt(ch.hi)}</dd></div>
              <div><dt className="text-muted">下线（{ch.names[2]}）</dt><dd className="num font-semibold text-down">{fmt(ch.lo)}</dd></div>
            </dl>
            <p className="rounded-lg bg-surface-2 px-3 py-2.5 text-[12px] leading-relaxed text-muted">
              {ch.current > ch.hi ? '当前估值高于上线，处于偏高区间。' : ch.current < ch.lo ? '当前估值低于下线，处于偏低区间。' : '当前估值在上下线之间。'}
              统计区间 {ch.dates[0]} ~ {ch.dates[ch.dates.length - 1]}，共 {ch.values.length} 个有效交易日；估值由当时已公布的财报计算，仅供参考。
            </p>
          </div>
        </div>
      )}
    </Card>
  )
}
