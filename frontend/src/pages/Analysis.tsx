import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Button, Card, Empty, ErrorBox, Field, Loading, PageHeader, Segmented } from '../components/ui'
import { Chart, axisStyle } from '../components/Chart'
import { DataTable, type Col } from '../components/DataTable'
import { FactorSelect, NeutralToggle, UniverseSelect } from '../components/FactorSelect'
import { FactorEditor, type Draft } from '../components/FactorEditor'
import { GroupMembers } from '../components/GroupMembers'
import { ResultStatus } from '../components/ResultStatus'
import { TimeRange, sliceWindow, type Win } from '../components/TimeRange'
import type { Row } from '../lib/api'
import { useAnalysis, useFetch, useStored } from '../lib/hooks'
import { marketKey } from '../lib/market'
import { factorLabel, useMeta } from '../lib/meta'
import { useColors } from '../lib/theme'
import { fmt, isNum, ratio, trendClass } from '../lib/format'
import type { Pool } from './Screener'

type Tab = 'board' | 'single' | 'corr'
interface Common { universe: string; start: string; freq: 'W' | 'M' | 'Q'; neutralize: string[]; min_amount: number; top_n: number }
interface Top { n: number; annual: number | null; net_annual: number | null; excess: number | null; max_drawdown: number | null; win: number | null; turnover: number | null; swaps: number | null; beat: number; years: number; recent: number | null }
interface Single {
  factor: string; label: string; groups: number
  stats: Record<string, any>
  ic: { dates: string[]; values: (number | null)[]; cum: (number | null)[]; ma12: (number | null)[] }
  quantiles: { dates: string[]; nav: Record<string, (number | null)[]>; universe: (number | null)[]; annual: (number | null)[] }
  decay: { lag: number; ic: number | null }[]
  tops: Top[]
  yearly: { year: number; ic: number | null; top_return: number | null }[]
}
interface Corr { factors: string[]; labels: string[]; matrix: (number | null)[][]; samples: number }

const FREQ = [{ value: 'W' as const, label: '周' }, { value: 'M' as const, label: '月' }, { value: 'Q' as const, label: '季' }]
const DEFAULT_CORR = ['ep', 'bp', 'dividend_yield', 'roe_ann', 'gross_margin', 'revenue_yoy', 'mom_20', 'mom_12_1', 'vol_60', 'turnover_20', 'float_mv', 'beta_60']

/** 从浅到深的单色相序列（G1 最浅 = 最差，GN 最深 = 最好） */
function ramp(n: number, dark: boolean) {
  const out: string[] = []
  for (let i = 0; i < n; i++) {
    const t = n === 1 ? 1 : i / (n - 1)
    const l = dark ? 38 + t * 40 : 82 - t * 50
    out.push(`hsl(229 ${dark ? 85 : 66}% ${l}%)`)
  }
  return out
}

function StatTile({ label, value, cls, sub }: { label: string; value: string; cls?: string; sub?: string }) {
  return (
    <div className="card px-4 py-3">
      <div className="text-[12px] text-muted">{label}</div>
      <div className={`num mt-0.5 text-[20px] font-semibold ${cls ?? ''}`}>{value}</div>
      {sub && <div className="text-[11px] text-faint">{sub}</div>}
    </div>
  )
}


/** "只买前几只"的表现列，看板与单因子页共用 */
const topCols: Col[] = [
  { key: 'net_annual', label: '扣成本年化', align: 'right', render: r => <b className={trendClass(r.net_annual)}>{ratio(r.net_annual, 1, true)}</b> },
  { key: 'excess', label: '超额', align: 'right', render: r => <span className={trendClass(r.excess)}>{ratio(r.excess, 1, true)}</span> },
  { key: 'max_drawdown', label: '最大回撤', align: 'right', render: r => ratio(r.max_drawdown, 1) },
  { key: 'recent', label: '近 3 年年化', align: 'right', render: r => <span className={trendClass(r.recent)}>{ratio(r.recent, 1, true)}</span> },
  { key: 'beat', label: '跑赢年数', align: 'right', render: r => (r.years ? `${r.beat} / ${r.years}` : '—') },
  { key: 'swaps', label: '每期换几只', align: 'right', render: r => fmt(r.swaps, 1) },
]

// ---------------- 因子看板 ----------------
function Board({ common, onPick }: { common: Common; onPick: (f: string) => void }) {
  const { data: rows, error: err, busy, run, ...status } = useAnalysis<Row[]>('/api/analysis/scoreboard')
  const key = JSON.stringify(common)
  useEffect(() => { run(JSON.parse(key)) }, [key, run])
  const cols: Col[] = [
    { key: 'label', label: '因子', render: r => <div><div className="font-medium">{r.label}</div><div className="text-[11px] text-faint">{r.group} · {r.better === 'high' ? '买最大的' : '买最小的'}</div></div> },
    ...topCols,
    { key: 'ic_mean', label: 'IC 均值', align: 'right', render: r => <span className="text-muted">{fmt(r.ic_mean, 3)}</span> },
    { key: 't_stat', label: 't 值', align: 'right', render: r => <span className={isNum(r.t_stat) && Math.abs(r.t_stat) >= 2 ? 'font-semibold' : 'text-muted'}>{fmt(r.t_stat, 1)}</span> },
  ]
  return (
    <Card title={`全因子看板 · 每期只买前 ${common.top_n} 只`} extra={<span className="text-[12px] text-faint"><ResultStatus {...status} /> · 点击一行看股票名单</span>}>
      {err && <ErrorBox error={err} />}
      {busy ? <Loading text="计算中…" /> : rows && (
        <>
          <DataTable cols={cols} rows={rows} rowKey="factor" maxHeight={760} onRowClick={r => onPick(r.factor)} />
          <p className="mt-3 text-[12px] leading-relaxed text-faint">
            每期等权买入分数最高的 {common.top_n} 只，下一期换仓；收益已扣佣金、滑点和印花税。同期全部股票等权年化 {ratio(rows[0]?.universe_annual, 1)}。
            这里按收盘价估算，没有考虑停牌和涨停买不进，选定后请用回测确认。因子越多，总会有几个碰巧好看：优先看跑赢年数多、近 3 年仍有效、换手少的。
          </p>
        </>
      )}
    </Card>
  )
}

// ---------------- 单因子 ----------------
function SingleView({ r, members, status }: { r: Single; members?: ReactNode; status?: ReactNode }) {
  const c = useColors()
  const s = r.stats
  const G = r.groups
  const colors = ramp(G, c.mode === 'dark')
  const qNames = Object.keys(r.quantiles.nav)
  const [win, setWin] = useState<Win>({ preset: 'ALL' })
  const icw = sliceWindow(r.ic.dates, { values: r.ic.values, ma12: r.ic.ma12 }, win)
  let acc = 0
  const icCum = icw.series.values.map(v => +(acc += v ?? 0).toFixed(4))
  const qSeries: Record<string, (number | null)[]> = { ...r.quantiles.nav, __u: r.quantiles.universe }
  const qw = sliceWindow(r.quantiles.dates, qSeries, win,
    [...qNames, '__u'])
  const range = <TimeRange value={win} onChange={setWin} presets={['1Y', '3Y', '5Y', 'ALL']} />
  return (
    <div className="space-y-4">
      <div className="-mb-2 text-right text-[12px] text-faint">{r.label} · {status}</div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatTile label="Rank IC 均值" value={fmt(s.ic_mean, 4)} cls={trendClass(s.ic_mean)} sub={`标准差 ${fmt(s.ic_std, 3)}`} />
        <StatTile label="年化 ICIR" value={fmt(s.ir_annual, 2)} sub={`单期 IR ${fmt(s.ir, 3)}`} />
        <StatTile label="IC>0 占比" value={ratio(s.ic_positive, 1)} sub={`t 值 ${fmt(s.t_stat, 2)}`} />
        <StatTile label={`G${G} 年化`} value={ratio(s.top_annual, 2, true)} cls={trendClass(s.top_annual)} sub={`夏普 ${fmt(s.top_sharpe, 2)} · 回撤 ${ratio(s.top_max_drawdown, 1)}`} />
        <StatTile label={`G${G} 超额(vs 池内等权)`} value={ratio(s.top_excess, 2, true)} cls={trendClass(s.top_excess)} sub={`池内等权年化 ${ratio(s.universe_annual, 1)}`} />
        <StatTile label="单调性" value={fmt(s.monotonicity, 2)} sub={`G${G} 换手 ${ratio(s.top_turnover, 0)} · 覆盖 ${fmt(s.avg_coverage, 0)} 只`} />
      </div>

      {r.tops.length > 0 && (
        <Card title="只买前几只" extra={<span className="text-[12px] text-faint">每期买分数最高的 N 只，等权，已扣交易成本</span>}>
          <DataTable rowKey="n" rows={r.tops as unknown as Row[]} cols={[{ key: 'n', label: '持股', render: x => <b>前 {x.n} 只</b> }, ...topCols]} />
          <p className="mt-2 text-[12px] text-faint">持股越少，结果越受个别股票影响，越可能是运气；请和 G{G} 一起看。</p>
        </Card>
      )}

      {members}

      <Card title="IC 序列" extra={<div className="flex items-center gap-3"><span className="text-[12px] text-faint">{s.start} ~ {s.end} · {s.periods} 期</span>{range}</div>}>
        <Chart height={380} option={{
          axisPointer: { link: [{ xAxisIndex: 'all' }] },
          legend: { data: ['单期 IC', '12 期均值', '累计 IC'] },
          grid: [{ left: 8, right: 16, top: 32, height: '46%', containLabel: true }, { left: 8, right: 16, top: '66%', height: '26%', containLabel: true }],
          xAxis: [
            { type: 'category', data: icw.dates, ...axisStyle(c), splitLine: { show: false }, axisLabel: { show: false } },
            { type: 'category', data: icw.dates, gridIndex: 1, ...axisStyle(c), splitLine: { show: false } },
          ],
          yAxis: [{ type: 'value', ...axisStyle(c), name: 'IC', nameTextStyle: { color: c.faint, fontSize: 11 } },
            { type: 'value', gridIndex: 1, ...axisStyle(c), name: '累计', nameTextStyle: { color: c.faint, fontSize: 11 } }],
          dataZoom: [{ type: 'inside', xAxisIndex: [0, 1] }],
          tooltip: { trigger: 'axis', valueFormatter: (v: any) => (isNum(v) ? v.toFixed(3) : '—') },
          series: [
            { name: '单期 IC', type: 'bar', barMaxWidth: 6, data: icw.series.values.map(v => ({ value: v, itemStyle: { color: (v ?? 0) >= 0 ? c.up : c.down, borderRadius: 2 } })) },
            { name: '12 期均值', type: 'line', data: icw.series.ma12, showSymbol: false, lineStyle: { width: 2, color: c.text }, itemStyle: { color: c.text } },
            { name: '累计 IC', type: 'line', xAxisIndex: 1, yAxisIndex: 1, data: icCum, showSymbol: false,
              lineStyle: { width: 2, color: c.accent }, itemStyle: { color: c.accent }, areaStyle: { color: c.accent, opacity: 0.08 } },
          ],
        }} />
      </Card>

      <Card title={`分层回测 · ${G} 组`} extra={<div className="flex items-center gap-3"><span className="text-[12px] text-faint">G1 最差 → G{G} 最好 · 等权 · 不计成本</span>{range}</div>}>
        <Chart height={380} option={{
          legend: { data: [...qNames, '池内等权'] },
          xAxis: { type: 'category', data: qw.dates, ...axisStyle(c), splitLine: { show: false } },
          yAxis: { type: 'value', scale: true, ...axisStyle(c) },
          dataZoom: [{ type: 'inside' }],
          tooltip: { trigger: 'axis', valueFormatter: (v: any) => (isNum(v) ? v.toFixed(3) : '—') },
          series: [
            ...qNames.map((g, i) => ({
              name: g, type: 'line' as const, data: qw.series[g], showSymbol: false,
              lineStyle: { width: i === G - 1 || i === 0 ? 2 : 1.4, color: colors[i] }, itemStyle: { color: colors[i] },
              endLabel: i === G - 1 || i === 0 ? { show: true, formatter: g, color: c.muted, fontSize: 11 } : undefined,
            })),
            { name: '池内等权', type: 'line', data: qw.series.__u, showSymbol: false, lineStyle: { width: 1.2, color: c.faint }, itemStyle: { color: c.faint } },
          ],
          grid: { left: 8, right: 40, top: 36, bottom: 8, containLabel: true },
        }} />
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="各组年化收益" extra={<span className="text-[12px] text-faint">全区间</span>}>
          <Chart height={260} option={{
            xAxis: { type: 'category', data: qNames, ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', ...axisStyle(c), axisLabel: { formatter: '{value}%', color: c.faint, fontSize: 11 } },
            tooltip: { trigger: 'item', valueFormatter: (v: any) => (isNum(v) ? `${v.toFixed(2)}%` : '—') },
            series: [{ type: 'bar', name: '年化', barMaxWidth: 36,
              data: r.quantiles.annual.map((v, i) => ({ value: v == null ? null : +(v * 100).toFixed(2), itemStyle: { color: colors[i], borderRadius: [4, 4, 0, 0] } })),
              label: { show: true, position: 'top', color: c.muted, fontSize: 11, formatter: (p: any) => `${p.value}%` } }],
          }} />
        </Card>
        <Card title="IC 衰减" extra={<span className="text-[12px] text-faint">因子对第 k 期之后收益的 IC</span>}>
          <Chart height={260} option={{
            xAxis: { type: 'category', data: r.decay.map(d => `+${d.lag}`), ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', ...axisStyle(c) },
            tooltip: { trigger: 'item', valueFormatter: (v: any) => (isNum(v) ? v.toFixed(4) : '—') },
            series: [{ type: 'bar', name: 'IC', barMaxWidth: 32,
              data: r.decay.map(d => ({ value: d.ic, itemStyle: { color: (d.ic ?? 0) >= 0 ? c.up : c.down, borderRadius: 4 } })),
              label: { show: true, position: 'top', color: c.muted, fontSize: 11, formatter: (p: any) => (isNum(p.value) ? p.value.toFixed(3) : '') } }],
          }} />
        </Card>
      </div>

      <Card title="分年度表现">
        <DataTable rowKey="year" maxHeight={420} rows={r.yearly as Row[]} cols={[
          { key: 'year', label: '年份' },
          { key: 'ic', label: 'IC 均值', align: 'right', render: x => <span className={trendClass(x.ic)}>{fmt(x.ic, 4)}</span> },
          { key: 'top_return', label: `G${G} 收益`, align: 'right', render: x => <span className={trendClass(x.top_return)}>{ratio(x.top_return, 1, true)}</span> },
        ]} />
      </Card>
    </div>
  )
}

function SingleTab({ common, factor, setFactor }: { common: Common; factor: string; setFactor: (f: string) => void }) {
  const { meta } = useMeta()
  const pools = useFetch<Pool[]>('/api/pools')
  const [groups, setGroups] = useState(5)
  const [direction, setDirection] = useState<string>('')
  const [poolId, setPoolId] = useState('')
  const { data: res, error: err, busy, run: analyze, ...status } = useAnalysis<Single>('/api/analysis/factor')
  const [editing, setEditing] = useState(false)
  // 试算中的公式只对当前选中的因子有效，换因子即失效
  const [draft, setDraft] = useState<(Draft & { of: string }) | null>(null)
  const active = draft && draft.of === factor ? draft : null
  // 分组列表与图表用同一组参数，只在分析完成后更新
  const [done, setDone] = useState<Record<string, unknown> | null>(null)
  const [shown, setShown] = useState<Record<string, unknown> | null>(null)
  const run = async () => {
    const body = {
      ...common, factor, groups, direction: active ? null : direction || null, pool_id: poolId || null,
      draft_expr: active?.expr ?? null, draft_better: active?.better ?? 'high',
    }
    setShown(body)
    if (await analyze(body)) setDone(d => (JSON.stringify(d) === JSON.stringify(body) ? d : body))
  }
  useEffect(() => { if (meta?.ready) run() }, [meta?.ready, factor, active?.expr, active?.better, JSON.stringify(common)]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="因子" className="w-[220px]"><FactorSelect value={factor} onChange={f => { setEditing(false); setFactor(f) }} /></Field>
          <Button variant="ghost" onClick={() => setEditing(e => !e)}>修改因子</Button>
          <Field label="方向" className="w-[160px]">
            <select className="field" disabled={!!active} value={active ? '' : direction} onChange={e => setDirection(e.target.value)}>
              <option value="">默认（{meta?.factors[factor]?.better === 'low' ? '越小越好' : '越大越好'}）</option>
              <option value="high">越大越好</option><option value="low">越小越好</option>
            </select>
          </Field>
          <Field label="分组数" className="w-[90px]"><input className="field num" type="number" min={2} max={10} value={groups} onChange={e => setGroups(+e.target.value)} /></Field>
          <Field label="附加股票池条件" className="w-[180px]">
            <select className="field" value={poolId} onChange={e => setPoolId(e.target.value)}>
              <option value="">无</option>
              {pools.data?.map(p => <option key={p.pool_id} value={p.pool_id}>{p.name}</option>)}
            </select>
          </Field>
          <Button onClick={run} disabled={busy}>{busy ? '计算中…' : '分析'}</Button>
        </div>
        {active && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-warn">正在试算修改后的公式（未保存）：<code className="font-mono">{active.expr}</code>
            <button className="cursor-pointer text-accent-text hover:underline" onClick={() => setDraft(null)}>还原为原因子</button></div>
        )}
        {!active && meta?.factors[factor]?.expr && <div className="mt-3 text-[12px] text-faint">公式：<code className="font-mono text-muted">{meta.factors[factor].expr}</code></div>}
      </Card>
      {editing && <FactorEditor key={factor} factor={factor} draft={active} onClose={() => setEditing(false)}
        onRun={d => setDraft({ ...d, of: factor })} onSaved={n => { setDraft(null); setEditing(false); setFactor(n) }} />}
      {err && <ErrorBox error={err} />}
      {busy && !res ? <Card><Loading text="计算 IC 与分层收益…" /></Card> : res ? <SingleView r={res} status={<ResultStatus {...status} />} members={(status.updating ? shown : done) && <GroupMembers body={(status.updating ? shown : done)!} label={res.label} />} /> : <Card><Empty text="选择因子后点击「分析」" /></Card>}
    </div>
  )
}

// ---------------- 相关性 ----------------
function CorrTab({ common }: { common: Common }) {
  const c = useColors()
  const { meta } = useMeta()
  const [names, setNames] = useStored<string[]>(marketKey('an_corr'), DEFAULT_CORR)
  const { data: res, error: err, busy, run: correlate, ...status } = useAnalysis<Corr>('/api/analysis/correlation')
  const run = () => correlate({ factors: names, universe: common.universe, start: common.start })
  useEffect(() => { if (meta?.ready) run() }, [meta?.ready, common.universe, common.start]) // eslint-disable-line react-hooks/exhaustive-deps
  const data = useMemo(() => res ? res.matrix.flatMap((row, i) => row.map((v, j) => [j, i, v == null ? null : +v.toFixed(2)])) : [], [res])
  const n = res?.labels.length ?? 0
  return (
    <div className="space-y-4">
      <Card title="选择因子" extra={<Button onClick={run} disabled={busy || names.length < 2}>{busy ? '计算中…' : '计算相关性'}</Button>}>
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(meta?.factors ?? {}).map(([k, f]) => {
            const on = names.includes(k)
            return (
              <button key={k} onClick={() => setNames(on ? names.filter(y => y !== k) : [...names, k])}
                className={`cursor-pointer rounded-md border px-2 py-1 text-[12px] transition ${on ? 'border-accent bg-accent-soft text-accent-text' : 'border-line text-muted hover:text-text'}`}>
                {f.label}
              </button>
            )
          })}
        </div>
      </Card>
      {err && <ErrorBox error={err} />}
      <Card title="截面 Spearman 相关系数（时间均值）" extra={res && <span className="text-[12px] text-faint"><ResultStatus {...status} /> · 抽样 {res.samples} 个截面 · 未做方向调整</span>}>
        {busy && !res ? <Loading /> : !res ? <Empty text="选择至少 2 个因子" /> : (
          <Chart height={Math.max(360, n * 34 + 120)} option={{
            tooltip: { trigger: 'item', formatter: (p: any) => `${res.labels[p.value[1]]} × ${res.labels[p.value[0]]}<br/><b>${p.value[2]}</b>` },
            grid: { left: 8, right: 8, top: 8, bottom: 56, containLabel: true },
            xAxis: { type: 'category', data: res.labels, ...axisStyle(c), splitLine: { show: false }, axisLabel: { color: c.muted, fontSize: 11, rotate: 40, interval: 0 } },
            yAxis: { type: 'category', data: res.labels, inverse: true, ...axisStyle(c), splitLine: { show: false }, axisLabel: { color: c.muted, fontSize: 11 } },
            visualMap: { min: -1, max: 1, calculable: false, orient: 'horizontal', left: 'center', bottom: 0, itemHeight: 160, itemWidth: 10,
              inRange: { color: [c.down, c.surface2, c.up] }, textStyle: { color: c.faint, fontSize: 11 } },
            series: [{ type: 'heatmap', data, label: { show: n <= 16, fontSize: 10, color: c.text },
              itemStyle: { borderColor: c.surface, borderWidth: 2, borderRadius: 3 } }],
          }} />
        )}
      </Card>
    </div>
  )
}

export default function Analysis() {
  const { meta } = useMeta()
  const [sp, setSp] = useSearchParams()
  // 网址里没有指定时，回到上次离开时的页签、因子和设置
  const [last, setLast] = useStored<{ tab: Tab; factor: string }>(marketKey('an_last'), { tab: 'board', factor: 'ep' })
  const tab = (sp.get('tab') as Tab) || last.tab
  const factor = sp.get('factor') || last.factor
  const [saved, setCommon] = useStored<Common>(marketKey('an_common'), { universe: 'all', start: '2015-01-01', freq: 'M', neutralize: [], min_amount: 0.5, top_n: 20 })
  const [linked, setLinked] = useState(sp.get('universe'))
  const common: Common = linked ? { ...saved, universe: linked } : saved
  const change = (x: Partial<Common>) => { if (x.universe) setLinked(null); setCommon({ ...common, ...x }) }
  useEffect(() => { setLast({ tab, factor }) }, [tab, factor, setLast])
  const set = (k: Record<string, string>) => setSp(p => { const n = new URLSearchParams(p); Object.entries(k).forEach(([a, b]) => n.set(a, b)); return n })
  return (
    <>
      <PageHeader eyebrow="Factor Analysis" title="因子分析"
        desc="Rank IC / ICIR、分层回测、IC 衰减与因子相关性；信号日收盘计算因子，前瞻收益为到下一信号日的后复权收益"
        right={<Segmented value={tab} onChange={v => set({ tab: v })} options={[
          { value: 'board', label: '因子看板' }, { value: 'single', label: '单因子' }, { value: 'corr', label: '相关性' }]} />} />
      <Card className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="股票池" className="w-[220px]"><UniverseSelect value={common.universe} onChange={v => change({ universe: v })} /></Field>
          <Field label="开始日期" className="w-[150px]"><input className="field num" type="date" value={common.start} onChange={e => change({ start: e.target.value })} /></Field>
          <div className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium text-muted">调仓频率</span>
            <Segmented value={common.freq} onChange={v => change({ freq: v })} options={FREQ} />
          </div>
          {tab === 'board' && (
            <div className="flex flex-col gap-1.5">
              <span className="text-[12px] font-medium text-muted">每期买几只</span>
              <Segmented value={common.top_n} onChange={v => change({ top_n: v })} options={[10, 20, 30].map(n => ({ value: n, label: `${n}` }))} />
            </div>
          )}
          {tab !== 'corr' && (
            <Field label="最低日均成交额(亿)" className="w-[130px]"><input className="field num" type="number" step="0.1" min={0} defaultValue={common.min_amount} key={common.min_amount}
              onBlur={e => change({ min_amount: Math.max(0, +e.target.value || 0) })} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }} /></Field>
          )}
          {tab !== 'corr' && (
            <div className="flex flex-col gap-1.5">
              <span className="text-[12px] font-medium text-muted">中性化</span>
              <NeutralToggle value={common.neutralize} onChange={v => change({ neutralize: v })} />
            </div>
          )}
          {tab === 'single' && <div className="ml-auto text-[12px] text-faint">当前：{factorLabel(meta, factor)}</div>}
        </div>
      </Card>
      {tab === 'board' && <Board common={common} onPick={f => set({ tab: 'single', factor: f })} />}
      {tab === 'single' && <SingleTab common={common} factor={factor} setFactor={f => set({ factor: f })} />}
      {tab === 'corr' && <CorrTab common={common} />}
    </>
  )
}
