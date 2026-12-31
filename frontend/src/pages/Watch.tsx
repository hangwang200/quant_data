import { useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { EChartsOption } from 'echarts'
import { Badge, Button, Card, Empty, ErrorBox, Loading, PageHeader, Segmented, cx } from '../components/ui'
import { Chart, axisStyle } from '../components/Chart'
import { DataTable, type Col } from '../components/DataTable'
import { StockSearch } from '../components/StockSearch'
import { RiskAlerts } from '../components/RiskAlerts'
import { FairValueButton, type Fair, type FairRule } from '../components/FairValue'
import { NotesPanel, type Note } from '../components/Notes'
import { TagEditor, removeWatch, saveWatch, type WatchItem } from '../components/WatchControls'
import { useFetch, useStored } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { byMarket, isUs } from '../lib/market'
import { fmt, pct, shortCode, trendClass } from '../lib/format'

type Basis = 'self' | 'market'
type Metric = 'pe_ttm' | 'pb'
const METRIC: Record<Metric, string> = { pe_ttm: 'PE(TTM)', pb: 'PB' }

interface Item extends WatchItem {
  name: string; industry: string | null; date: string | null; close?: number; pct_chg?: number; pe_ttm?: number | null; pb?: number | null
  roe_ann?: number | null; val: Record<Metric, Record<Basis, number | null>>
  biz_auto: number | null; biz_parts: Record<string, { value: number | null; rank: number | null }>
  n_notes: number; last_note: Note | null; fair: Fair | null
}
interface Data { date: string | null; years: number; biz_parts: Record<string, string>; rows: Item[]; fair_rule: FairRule }
type Quad = 'cheap_good' | 'rich_good' | 'cheap_bad' | 'rich_bad'
const QUADS: { key: Quad; label: string }[] = [
  { key: 'cheap_good', label: '便宜 · 好生意' }, { key: 'rich_good', label: '贵 · 好生意' },
  { key: 'cheap_bad', label: '便宜 · 差生意' }, { key: 'rich_bad', label: '贵 · 差生意' },
]
/** 图上用的最终分数：手动分优先。metric 是这家公司实际选用的指标，val_man 是该指标下的手动分 */
interface Scored extends Omit<Item, 'val'> { val: number | null; val_man: number | null; metric: Metric; used: Metric | null; val_auto: number | null; biz: number | null; quad: Quad | null }

function score(r: Item, basis: Basis, boardMetric: Metric): Scored {
  const metric = r.val_metric ?? boardMetric
  const val_man = metric === 'pb' ? r.val_manual_pb : r.val_manual
  const valid = (m: Metric) => { const v = r[m]; return v != null && v > 0 }
  // 选 PE 但公司亏损时改用 PB；选 PB 时不替换
  const used = valid(metric) ? metric : metric === 'pe_ttm' && valid('pb') ? 'pb' : null
  const val_auto = used && r.val[used][basis]
  const val = val_man ?? val_auto, biz = r.biz_manual ?? r.biz_auto
  const quad = val == null || biz == null ? null : `${val < 50 ? 'cheap' : 'rich'}_${biz >= 50 ? 'good' : 'bad'}` as Quad
  return { ...r, val, val_man, metric, used, val_auto, biz, quad }
}

const esc = (s: string) => s.replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]!))

/** 图上的名称：美股公司名太长，用代码 */
const dotName = (r: Scored) => (isUs ? shortCode(r.code) : r.name)

type Side = 'right' | 'left' | 'top' | 'bottom'
/** 依次尝试右、左、上、下，取第一个不出界、不压住其他圆点和名称的位置（按约 620×480 像素的绘图区估算） */
function placeLabels(rows: Scored[]): Map<string, Side> {
  const dots = rows.map(r => ({ code: r.code, x: r.val! * 6.2, y: (100 - r.biz!) * 4.8 }))
  const boxes: number[][] = []
  const out = new Map<string, Side>()
  const hit = (a: number[], b: number[]) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]
  rows.forEach((r, i) => {
    const { x, y } = dots[i]
    const w = [...dotName(r)].reduce((n, ch) => n + (ch.charCodeAt(0) > 255 ? 12 : 8), 0)
    const at: Record<Side, number[]> = {
      right: [x + 10, y - 8, x + 12 + w, y + 8], left: [x - 12 - w, y - 8, x - 10, y + 8],
      top: [x - w / 2, y - 26, x + w / 2, y - 10], bottom: [x - w / 2, y + 10, x + w / 2, y + 26],
    }
    const inside = (b: number[]) => b[0] >= -24 && b[2] <= 630 && b[1] >= 0 && b[3] <= 480
    const free = (b: number[]) => !boxes.some(o => hit(b, o)) && !dots.some((d, j) => j !== i && hit(b, [d.x - 7, d.y - 7, d.x + 7, d.y + 7]))
    const sides: Side[] = ['right', 'left', 'top', 'bottom']
    const side = sides.find(s => inside(at[s]) && free(at[s])) ?? sides.find(s => inside(at[s]))!
    boxes.push(at[side]); out.set(r.code, side)
  })
  return out
}

function Quadrant({ rows, sel, onSelect }: { rows: Scored[]; sel: string | null; onSelect: (code: string) => void }) {
  const c = useColors()
  const events = useMemo(() => ({ click: (p: any) => { if (p.data?.code) onSelect(p.data.code) } }), [onSelect])
  const option = useMemo((): EChartsOption => {
    const area = (label: string, x: number, y: number, color: string, position: string) => [
      { name: label, xAxis: x, yAxis: y, itemStyle: { color, opacity: 0.07 }, label: { show: true, position, color: c.muted, fontSize: 12, fontWeight: 600, distance: 8 } },
      { xAxis: x + 50, yAxis: y + 50 },
    ]
    const sides = placeLabels(rows)
    return {
      legend: { show: false },
      grid: { left: 34, right: 20, top: 12, bottom: 28, containLabel: true },
      tooltip: {
        trigger: 'item',
        formatter: (p: any) => {
          const r: Scored | undefined = rows.find(x => x.code === p.data?.code)
          if (!r) return ''
          return `<b>${esc(r.name)}</b> ${shortCode(r.code)}<br/>估值 ${fmt(r.val, 0)}${r.val_man != null ? '（手动）' : ''} · 生意模式 ${fmt(r.biz, 0)}${r.biz_manual != null ? '（手动）' : ''}`
            + `<br/>PE ${fmt(r.pe_ttm, 1)} · PB ${fmt(r.pb, 2)} · ROE ${pct(r.roe_ann, 1)}${r.tags.length ? `<br/>${esc(r.tags.join(' / '))}` : ''}`
        },
      },
      xAxis: { type: 'value', min: 0, max: 100, interval: 25, name: '便宜  ←  估值  →  贵', nameLocation: 'middle', nameGap: 28, nameTextStyle: { color: c.muted }, ...axisStyle(c), splitLine: { show: false } },
      yAxis: { type: 'value', min: 0, max: 100, interval: 25, name: '坏  ←  生意模式  →  好', nameLocation: 'middle', nameGap: 42, nameTextStyle: { color: c.muted }, ...axisStyle(c), splitLine: { show: false } },
      series: [{
        type: 'scatter',
        data: rows.map(r => {
          const manual = r.val_man != null || r.biz_manual != null, on = r.code === sel
          return {
            name: dotName(r), code: r.code, label: { position: sides.get(r.code) }, value: [r.val!, r.biz!], symbolSize: on ? 18 : 12,
            itemStyle: { color: manual ? c.surface : c.accent, borderColor: on ? c.text : c.accent, borderWidth: on || manual ? 2.5 : 0 },
          }
        }) as any,
        label: { show: true, position: 'right', formatter: '{b}', color: c.text, fontSize: 12 },
        emphasis: { scale: 1.2 },
        markArea: { silent: true, data: [
          area('便宜 · 好生意', 0, 50, c.down, 'insideTopLeft'), area('贵 · 好生意', 50, 50, c.warn, 'insideTopRight'),
          area('便宜 · 差生意', 0, 0, c.series[5], 'insideBottomLeft'), area('贵 · 差生意', 50, 0, c.up, 'insideBottomRight'),
        ] as any },
        markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: c.faint, type: 'solid', width: 1 }, data: [{ xAxis: 50 }, { yAxis: 50 }] },
      }],
    }
  }, [rows, sel, c])
  return <Chart height={540} option={option} onEvents={events} />
}

function ScoreSlider({ label, ends, auto, manual, onSave }: {
  label: string; ends: [string, string]; auto: number | null; manual: number | null; onSave: (v: number | null) => Promise<boolean>
}) {
  // 松手后继续显示拖到的值，不等重新加载；保存失败才退回
  const [drag, setDrag] = useState<number | null>(null)
  const sent = useRef<number | null>(manual)
  const v = drag ?? manual ?? auto
  const commit = async () => {
    if (drag == null || drag === sent.current) return
    sent.current = drag
    if (!await onSave(drag)) { sent.current = manual; setDrag(null) }
  }
  const restore = () => { sent.current = null; setDrag(null); onSave(null) }
  return (
    <div>
      <div className="flex items-center justify-between text-[13px]">
        <span className="font-medium">{label} <span className="num">{v == null ? '—' : Math.round(v)}</span></span>
        {manual != null ? <button className="cursor-pointer text-[12px] text-accent-text hover:underline" onClick={restore}>恢复自动分{auto != null ? `（${Math.round(auto)}）` : ''}</button>
          : <span className="text-[12px] text-faint">{auto == null ? '无自动分，拖动打分' : '自动分，拖动可改'}</span>}
      </div>
      <div className="mt-1 flex items-center gap-2 text-[12px] text-faint">{ends[0]}
        <input type="range" min={0} max={100} aria-label={label} className="min-w-0 flex-1 accent-[var(--accent)]" value={v ?? 50}
          onChange={e => setDrag(+e.target.value)} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />{ends[1]}</div>
    </div>
  )
}

function Detail({ r, parts, allTags, basisText, boardMetric, onSave, onRemove, onNote }: {
  r: Scored; parts: Record<string, string>; allTags: string[]; basisText: string; boardMetric: Metric
  onSave: (ch: Parameters<typeof saveWatch>[1]) => Promise<boolean>; onRemove: () => void; onNote: () => void
}) {
  const nav = useNavigate()
  return (
    <div className="space-y-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-[18px] font-bold">{r.name} <span className="num text-[13px] font-normal text-faint">{shortCode(r.code)}</span></div>
          <div className="num mt-0.5 text-[12px] text-muted">{r.industry ?? '—'} · PE {fmt(r.pe_ttm, 1)} · PB {fmt(r.pb, 2)} · 关注于 {r.created_at.slice(0, 10)}</div>
        </div>
        <div className="flex shrink-0 gap-1"><Button variant="ghost" onClick={() => nav(`/stock/${r.code}`)}>个股看板</Button><Button variant="danger" onClick={onRemove}>取消关注</Button></div>
      </div>
      <TagEditor key={r.code} tags={r.tags} suggestions={allTags} onChange={tags => onSave({ tags })} />
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2 text-[13px]"><span className="text-muted">这家公司的估值看</span>
          <Segmented value={r.val_metric ?? 'board'} onChange={v => onSave({ val_metric: v === 'board' ? null : v })}
            options={[{ value: 'board', label: `跟随看板（${boardMetric === 'pb' ? 'PB' : 'PE'}）` }, { value: 'pe_ttm', label: 'PE' }, { value: 'pb', label: 'PB' }]} /></div>
        <ScoreSlider key={`${r.code}-${r.metric}`} label={`估值（${r.metric === 'pb' ? 'PB' : 'PE'}）`} ends={['便宜', '贵']} auto={r.val_auto} manual={r.val_man}
          onSave={v => onSave(r.metric === 'pb' ? { val_manual_pb: v } : { val_manual: v })} />
        <div className="text-[12px] text-faint">
          {r.used ? `自动分按 ${METRIC[r.used]}${r.used !== r.metric ? '（当前亏损，PE 无效）' : ''} ${basisText}` : r.metric === 'pb' ? '净资产为负或缺数据，PB 无效' : '当前 PE、PB 都无效'}；PE、PB 的手动分分别保存
        </div>
      </div>
      <ScoreSlider key={`${r.code}-b`} label="生意模式" ends={['坏', '好']} auto={r.biz_auto} manual={r.biz_manual} onSave={v => onSave({ biz_manual: v })} />
      <table className="-mt-2 w-full text-[12px]">
        <tbody>
          {Object.entries(parts).map(([k, label]) => {
            const p = r.biz_parts[k]
            return (
              <tr key={k} className="border-b border-line/70"><td className="py-1.5 text-muted">{label}</td>
                <td className="num text-right">{p?.value == null ? (k === 'cash' && p?.rank != null ? '合计亏损' : '—') : k === 'cash' ? fmt(p.value, 2) : pct(p.value, 1)}</td>
                <td className="num w-24 text-right text-faint">{p?.rank == null ? '不计' : `分位 ${Math.round(p.rank)}`}</td></tr>
            )
          })}
        </tbody>
      </table>
      <div><h3 className="mb-2 text-[13px] font-semibold">笔记</h3><NotesPanel key={r.code} code={r.code} onChanged={onNote} /></div>
    </div>
  )
}

export default function Watch() {
  const [basis, setBasis] = useStored<Basis>('watch_basis', 'self')
  const [metric, setMetric] = useStored<Metric>('watch_metric', 'pe_ttm')
  const [years, setYears] = useStored<number>('watch_years', 5)
  const { data, error, reload } = useFetch<Data>(`/api/watch/board?years=${years}`)
  const [tag, setTag] = useState<string | null>(null)
  const [quad, setQuad] = useState<Quad | null>(null)
  const [q, setQ] = useState('')
  const [sel, setSel] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const scored = useMemo(() => (data?.rows ?? []).map(r => score(r, basis, metric)), [data, basis, metric])
  const allTags = useMemo(() => [...new Set(scored.flatMap(r => r.tags))].sort(), [scored])
  const activeTag = tag && allTags.includes(tag) ? tag : null
  const rows = useMemo(() => {
    const k = q.trim().toLowerCase()
    return scored.filter(r => (!activeTag || r.tags.includes(activeTag)) && (!quad || r.quad === quad)
      && (!k || [r.name, r.code, r.industry ?? '', ...r.tags].some(s => s.toLowerCase().includes(k))))
  }, [scored, activeTag, quad, q])
  const plotted = useMemo(() => rows.filter(r => r.quad), [rows])
  const missing = rows.filter(r => !r.quad)
  const cur = scored.find(r => r.code === sel)
  const act = async (f: () => Promise<unknown>) => {
    setErr(null)
    try { await f(); reload(); return true } catch (e) { setErr((e as Error).message); return false }
  }
  const basisText = basis === 'self' ? `近 ${years} 年自身分位` : '全市场分位'

  const cols: Col[] = [
    { key: 'name', label: '股票', render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{shortCode(r.code)}</div></div> },
    { key: 'tags', label: '标签', sortable: false, render: r => <span className="flex flex-wrap gap-1">{r.tags.map((t: string) => <Badge key={t} tone="accent">{t}</Badge>)}</span> },
    { key: 'quad', label: '象限', render: r => QUADS.find(x => x.key === r.quad)?.label ?? '缺数据' },
    { key: 'val', label: '估值分', align: 'right', render: r => <>{fmt(r.val, 0)}<span className="text-faint">{`${r.used && r.used !== metric ? (r.used === 'pb' ? ' PB' : ' PE') : ''}${r.val_man != null ? ' 手动' : ''}`}</span></> },
    { key: 'biz', label: '生意分', align: 'right', render: r => <>{fmt(r.biz, 0)}{r.biz_manual != null && <span className="text-faint"> 手动</span>}</> },
    { key: 'close', label: '收盘价', align: 'right', render: r => fmt(r.close) },
    { key: 'pct_chg', label: '涨跌幅', align: 'right', render: r => <span className={trendClass(r.pct_chg)}>{pct(r.pct_chg, 2, true)}</span> },
    { key: 'pe_ttm', label: 'PE(TTM)', align: 'right', render: r => fmt(r.pe_ttm, 1) },
    { key: 'pb', label: 'PB', align: 'right', render: r => fmt(r.pb, 2) },
    { key: 'roe_ann', label: 'ROE', align: 'right', render: r => pct(r.roe_ann, 1) },
    { key: 'n_notes', label: '笔记', render: r => (r.last_note ? <div className="max-w-64"><div className="truncate">{r.last_note.content}</div><div className="text-[11px] text-faint">{r.last_note.created_at.slice(0, 10)} · 共 {r.n_notes} 条</div></div> : '—') },
  ]

  return (
    <>
      <PageHeader eyebrow="Watchlist" title="关注看板" desc="关注的公司按估值和生意模式落在四个象限；点击圆点可改标签、打分和记笔记"
        right={<StockSearch placeholder={byMarket({ cn: '添加 A 股…', hk: '添加港股…', us: '添加美股…' })} onSelect={r => act(async () => { await saveWatch(r.code, {}); setSel(r.code) })} />} />
      {err && <div className="mb-4"><ErrorBox error={err} /></div>}
      {error ? <ErrorBox error={error} /> : !data ? <Loading /> : !data.rows.length ? (
        <Card><Empty text="还没有关注的公司。用右上角搜索添加，或在选股器、个股看板里点 ☆。" /></Card>
      ) : (
        <>
          <RiskAlerts watchKey={data.rows.map(r => r.code).join(',')} />
          <div className="card mb-4 flex flex-wrap items-center gap-x-5 gap-y-2.5 px-5 py-3 text-[12px] text-muted">
            <div className="flex items-center gap-2">估值指标<Segmented value={metric} onChange={setMetric} options={[{ value: 'pe_ttm', label: 'PE' }, { value: 'pb', label: 'PB' }]} /></div>
            <div className="flex items-center gap-2">对比范围<Segmented value={basis} onChange={setBasis} options={[{ value: 'self', label: '自身历史' }, { value: 'market', label: '全市场' }]} /></div>
            {basis === 'self' && <Segmented value={years} onChange={setYears} options={[3, 5, 10].map(y => ({ value: y, label: `${y}年` }))} />}
            <input className="field h-8 w-44 text-[13px]" placeholder="名称、行业或标签" value={q} onChange={e => setQ(e.target.value)} />
            <FairValueButton rows={rows} board={metric} rule={data.fair_rule} years={data.years} date={data.date} onSave={(code, ch) => act(() => saveWatch(code, ch))} />
            {allTags.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">标签
                {allTags.map(t => <button key={t} className="cursor-pointer" aria-pressed={t === activeTag} onClick={() => setTag(t === activeTag ? null : t)}><Badge tone={t === activeTag ? 'accent' : 'neutral'}>{t} {scored.filter(r => r.tags.includes(t)).length}</Badge></button>)}
              </div>
            )}
          </div>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            {QUADS.map(x => (
              <button key={x.key} aria-pressed={quad === x.key} onClick={() => setQuad(quad === x.key ? null : x.key)}
                className={cx('card cursor-pointer px-4 py-2.5 text-left', quad === x.key && 'border-accent')}>
                <span className="text-[12px] text-muted">{x.label}</span><span className="num ml-2 text-[18px] font-semibold">{scored.filter(r => r.quad === x.key).length}</span>
              </button>
            ))}
          </div>
          <div className="grid items-start gap-4 xl:grid-cols-[1.6fr_1fr]">
            <Card title={`估值 × 生意模式 · ${plotted.length} 家`} extra={<span className="text-[12px] text-faint">空心 = 含手动打分 · 数据 {data.date}</span>}>
              <Quadrant rows={plotted} sel={sel} onSelect={setSel} />
              {missing.length > 0 && (
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[12px] text-muted">缺少自动分，未入图（点开可手动打分）：
                  {missing.map(r => <button key={r.code} className="cursor-pointer" onClick={() => setSel(r.code)}><Badge tone="warn">{r.name}</Badge></button>)}
                </div>
              )}
              <p className="mt-3 text-[12px] leading-relaxed text-faint">
                估值分：{METRIC[metric]} 的{basisText}{metric === 'pe_ttm' ? '，亏损时改用 PB' : ''}；在公司详情里单独选了 PE 或 PB 的以该选择为准。生意模式分：最近 5 份年报的 ROE、最差年 ROE、毛利率、现金流 ÷ 净利润在同市场内分位的平均，金融业只看 ROE 两项。
                自动分只反映财务结果，不含竞争格局等判断，建议按自己的看法手动调整。
              </p>
            </Card>
            <Card>{cur ? <Detail r={cur} parts={data.biz_parts} allTags={allTags} basisText={basisText} boardMetric={metric} onSave={ch => act(() => saveWatch(cur.code, ch))}
              onRemove={() => act(async () => { if (await removeWatch(cur, cur.name)) setSel(null) })} onNote={reload} /> : <Empty text="点击图中的圆点或下方表格查看公司" />}</Card>
          </div>
          <Card className="mt-4" title={`关注列表 · ${rows.length} 家`}><DataTable cols={cols} rows={rows} onRowClick={r => setSel(r.code)} /></Card>
        </>
      )}
    </>
  )
}
