import { useState } from 'react'
import { Button, Card, Empty, ErrorBox, Loading, Segmented } from './ui'
import { Chart, axisStyle } from './Chart'
import { api } from '../lib/api'
import { useColors } from '../lib/theme'
import { fmt, ratio } from '../lib/format'

interface Item { name: string; exposure: number; ret: number; risk: number }
interface Group { key: string; label: string; ret: number; risk: number; risk_share: number }
interface View {
  ann_return: number; ann_vol: number; groups: Group[]; industry: Item[]; style: Item[]
  cumulative: { dates: string[] } & Record<string, any>
  yearly: { years: number[] } & Record<string, any>
}
interface Result { start: string; end: string; days: number; r2: number; coverage: number; total: View; excess: View }

const pct = (v: number | null | undefined, d = 2) => (v == null ? '—' : ratio(v, d))

function Breakdown({ title, items, kind }: { title: string; items: Item[]; kind: 'industry' | 'style' }) {
  const c = useColors()
  const sorted = [...items].sort((a, b) => Math.abs(b.risk) - Math.abs(a.risk))
  const bar = (field: 'risk' | 'ret', name: string, color: string) => ({
    name, type: 'bar' as const, barMaxWidth: 10, itemStyle: { color, borderRadius: 2 }, data: sorted.map(i => +(i[field] * 100).toFixed(2)),
  })
  return (
    <Card title={title}>
      <Chart height={sorted.length * 30 + 70} option={{
        legend: { data: ['风险贡献', '收益贡献'] }, tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v: any) => `${v}%` },
        xAxis: { type: 'value', ...axisStyle(c), axisLabel: { formatter: '{value}%', color: c.faint, fontSize: 11 } },
        yAxis: { type: 'category', data: sorted.map(i => i.name), inverse: true, ...axisStyle(c), splitLine: { show: false } },
        series: [bar('risk', '风险贡献', c.accent), bar('ret', '收益贡献', c.series[1])],
      }} />
      <table className="mt-2 w-full text-[12px]">
        <thead><tr className="border-b border-line text-muted">
          <th className="py-1.5 text-left font-medium">{kind === 'industry' ? '行业大类' : '风格'}</th>
          <th className="text-right font-medium">平均{kind === 'industry' ? '权重' : '暴露(σ)'}</th>
          <th className="text-right font-medium">风险贡献</th><th className="text-right font-medium">收益贡献</th></tr></thead>
        <tbody>{sorted.map(i => (
          <tr key={i.name} className="border-b border-line last:border-0"><td className="py-1.5">{i.name}</td>
            <td className="num text-right">{kind === 'industry' ? pct(i.exposure, 1) : fmt(i.exposure, 2)}</td>
            <td className="num text-right">{pct(i.risk)}</td><td className="num text-right">{pct(i.ret)}</td></tr>
        ))}</tbody>
      </table>
    </Card>
  )
}

function Report({ r }: { r: Result }) {
  const c = useColors()
  const [mode, setMode] = useState<'excess' | 'total'>('excess')
  const v = r[mode]
  const excess = mode === 'excess'
  const color = (i: number) => c.series[i % c.series.length]
  const names = v.groups.map(g => g.label)
  const top = [...v.groups].sort((a, b) => Math.abs(b.risk) - Math.abs(a.risk))[0]
  const topItem = [...v.industry.map(i => ({ ...i, type: '行业' })), ...v.style.map(i => ({ ...i, type: '风格' }))]
    .sort((a, b) => Math.abs(b.risk) - Math.abs(a.risk))[0]
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <Segmented value={mode} onChange={setMode} options={[{ value: 'excess', label: '超额收益' }, { value: 'total', label: '组合总体' }]} />
        <span className="text-[12px] text-faint">{r.start} ~ {r.end} · {r.days} 日 · 截面回归平均 R² {pct(r.r2, 0)} · 持仓暴露覆盖 {pct(r.coverage, 1)}</span>
      </div>

      <Card title={excess ? '超额收益与跟踪误差拆解' : '组合收益与波动拆解'}
        extra={<span className="num text-[12px] text-faint">{excess ? '年化超额' : '年化收益'}（算术） {pct(v.ann_return)} · {excess ? '跟踪误差' : '年化波动'} {pct(v.ann_vol)}</span>}>
        <table className="w-full text-[12px]">
          <thead><tr className="border-b border-line text-muted">
            <th className="py-2 text-left font-medium">来源</th><th className="text-right font-medium">收益贡献</th>
            <th className="text-right font-medium">风险贡献</th><th className="text-right font-medium">风险占比</th></tr></thead>
          <tbody>{v.groups.map(g => (
            <tr key={g.key} className="border-b border-line"><td className="py-1.5">{g.label}</td>
              <td className="num text-right">{pct(g.ret)}</td><td className="num text-right">{pct(g.risk)}</td><td className="num text-right">{pct(g.risk_share, 1)}</td></tr>
          ))}
            <tr className="font-semibold"><td className="py-1.5">合计</td><td className="num text-right">{pct(v.ann_return)}</td>
              <td className="num text-right">{pct(v.ann_vol)}</td><td className="num text-right">100%</td></tr>
          </tbody>
        </table>
        <p className="mt-3 text-[12px] text-muted">
          主要风险来源：<b>{top.label}</b>（占 {pct(top.risk_share, 0)}）
          {topItem && <>；单项最大的是{topItem.type}「<b>{topItem.name}</b>」（风险贡献 {pct(topItem.risk)}）</>}。
          风险贡献为负表示该项在对冲其他风险。
        </p>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="累计收益贡献（日收益简单累加）">
          <Chart height={300} option={{
            legend: { data: names }, grid: { left: 8, right: 16, top: 56, bottom: 8, containLabel: true },
            tooltip: { trigger: 'axis', valueFormatter: (x: any) => (typeof x === 'number' ? `${(x * 100).toFixed(1)}%` : '—') },
            xAxis: { type: 'category', data: v.cumulative.dates, ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', ...axisStyle(c), axisLabel: { formatter: (x: number) => `${(x * 100).toFixed(0)}%`, color: c.faint, fontSize: 11 } },
            series: v.groups.map((g, i) => ({ name: g.label, type: 'line' as const, showSymbol: false, data: v.cumulative[g.key], lineStyle: { width: 1.6, color: color(i) }, itemStyle: { color: color(i) } })),
          }} />
        </Card>
        <Card title="分年度收益贡献">
          <Chart height={300} option={{
            legend: { data: names }, grid: { left: 8, right: 16, top: 56, bottom: 8, containLabel: true },
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (x: any) => `${x}%` },
            xAxis: { type: 'category', data: v.yearly.years.map(String), ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', ...axisStyle(c), axisLabel: { formatter: '{value}%', color: c.faint, fontSize: 11 } },
            series: v.groups.map((g, i) => ({ name: g.label, type: 'bar' as const, stack: 'y', barMaxWidth: 22, itemStyle: { color: color(i) }, data: v.yearly[g.key].map((x: number) => +(x * 100).toFixed(2)) })),
          }} />
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Breakdown title={excess ? '行业贡献（相对基准）' : '行业贡献'} items={v.industry} kind="industry" />
        <Breakdown title={excess ? '风格贡献（相对基准）' : '风格贡献'} items={v.style} kind="style" />
      </div>
      <p className="text-[11px] leading-relaxed text-faint">
        方法：每日对全市场做"行业大类 + 8 个风格"的截面回归（暴露按月末更新），特质为模型无法解释的部分；风险贡献 = 分项与总收益的协方差 ÷ 总波动，各项可加。
        基准按成分股流通市值加权近似（上证指数用全部沪市股票，创业板指、科创50 用整个板块），与指数实际收益之差单列为"基准复制误差"。行业按当前分类。
      </p>
    </div>
  )
}

export function Attribution({ runId }: { runId: string }) {
  const [res, setRes] = useState<Result | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true); setErr(null)
    try { setRes(await api.get<Result>(`/api/backtests/${runId}/attribution`)) }
    catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={run} disabled={busy}>{busy ? '归因中…' : res ? '重新计算' : '开始归因'}</Button>
          <span className="text-[12px] text-faint">按本次回测的参数用当前数据重放持仓，再做行业 / 风格 / 特质拆解</span>
        </div>
      </Card>
      {err && <ErrorBox error={err} />}
      {busy ? <Card><Loading text="重放持仓并逐日回归（约 1 分钟，之后有缓存）…" /></Card>
        : res ? <Report r={res} /> : !err && <Card><Empty text="点击「开始归因」" /></Card>}
    </div>
  )
}
