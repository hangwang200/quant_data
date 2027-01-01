import { byMarket, market } from '../lib/market'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Card, ErrorBox, Loading, PageHeader, Segmented, cx } from '../components/ui'
import { DataTable, type Col } from '../components/DataTable'
import { FILTER_EXAMPLES, FormulaExamples } from '../components/FormulaExamples'
import { FactorSelect } from '../components/FactorSelect'
import { api, type Row } from '../lib/api'
import { useFetch } from '../lib/hooks'
import { factorLabel, useMeta } from '../lib/meta'
import { StarButton, useWatch } from '../components/WatchControls'
import { fmt, pct, shortCode } from '../lib/format'

export interface Rule { field: string; min: number | null; max: number | null }
export interface OrderKey { field: string; desc: boolean }
export interface Weight { field: string; weight: number; desc: boolean }
export interface Pool { pool_id: string; name: string; rules: { rules: Rule[]; industries: string[]; exclude_st: boolean; expr?: string | null; order?: OrderKey[]; limit?: number | null; weights?: Weight[] }; created_at: string }

const PRESETS: { name: string; desc: string; rules: Rule[] }[] = [
  { name: '低估值高盈利', desc: 'PE<20 · ROE>12%', rules: [{ field: 'pe_ttm', min: 0, max: 20 }, { field: 'roe_ann', min: 12, max: null }] },
  { name: '高质量', desc: 'ROE>15% · 毛利率>30%', rules: [{ field: 'roe_ann', min: 15, max: null }, { field: 'gross_margin', min: 30, max: null }] },
  { name: '低波稳健', desc: '60日波动率<25% · PB<3', rules: [{ field: 'vol_60', min: null, max: 25 }, { field: 'pb', min: 0, max: 3 }] },
  { name: '成长动量', desc: '营收同比>20% · 60日动量>0', rules: [{ field: 'revenue_yoy', min: 20, max: null }, { field: 'mom_60', min: 0, max: null }] },
  { name: '高股息', desc: '股息率>4% · 分红率 30–80%', rules: [{ field: 'dividend_yield', min: 4, max: null }, { field: 'payout_ratio', min: 30, max: 80 }] },
  { name: '现金牛', desc: 'ROE>12% · 现金流/EPS>1', rules: [{ field: 'roe_ann', min: 12, max: null }, { field: 'ocf_to_eps', min: 1, max: null }] },
  // 人均指标只有 A 股
  ...(market === 'cn' ? [
    { name: '经营效率高', desc: '人均净利润>50万 · ROE>10%', rules: [{ field: 'net_profit_pc', min: 50, max: null }, { field: 'roe_ann', min: 10, max: null }] },
    { name: '人均创收高', desc: '人均营收>300万 · 人均营业利润>30万', rules: [{ field: 'revenue_pc', min: 300, max: null }, { field: 'op_profit_pc', min: 30, max: null }] },
  ] : []),
]

const numOrNull = (s: string) => (s.trim() === '' || Number.isNaN(+s) ? null : +s)

// 一类条件一行：左边标签，右边内容
const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="grid grid-cols-[40px_1fr] items-start gap-2">
    <span className="pt-1.5 font-medium text-muted">{label}</span>
    <div className="flex flex-wrap items-center gap-1.5">{children}</div>
  </div>
)
const Chip = ({ on = false, onClick, children, title }: { on?: boolean; onClick: () => void; children: React.ReactNode; title?: string }) => (
  <button onClick={onClick} title={title}
    className={cx('cursor-pointer rounded-full border px-2.5 py-1 text-[12px] transition',
      on ? 'border-accent bg-accent-soft text-accent-text' : 'border-line text-muted hover:border-accent hover:bg-surface-2')}>{children}</button>
)
const SCORE = '_score'   // 综合分列，由后端按权重算出
const box = 'inline-flex items-center gap-1 rounded-lg border border-line py-0.5 pr-1.5 pl-1'
const bare = '!h-6 !w-auto cursor-pointer !border-0 !bg-transparent !px-1 text-[12px] !shadow-none outline-none'

export default function Screener() {
  const nav = useNavigate()
  const { meta } = useMeta()
  const [rules, setRules] = useState<Rule[]>(PRESETS[0].rules)
  const [inds, setInds] = useState<string[]>([])
  const [expr, setExpr] = useState('')
  const [draft, setDraft] = useState('')          // 公式输入框里的内容，回车或离开输入框时才生效
  const [showExpr, setShowExpr] = useState(false)
  const [order, setOrder] = useState<OrderKey[]>([])
  const [limit, setLimit] = useState<number | null>(null)
  const [weights, setWeights] = useState<Weight[]>([])
  const [res, setRes] = useState<{ date: string; count: number; shown: number; rows: Row[]; score_expr: string | null } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [poolName, setPoolName] = useState('')
  const pools = useFetch<Pool[]>('/api/pools')
  const watch = useWatch()

  // 因子"好的方向"：越低越好（PE、波动率等）升序，其余降序
  const goodDesc = (f: string) => meta?.factors[f]?.better !== 'low'
  const defOrder = (r: Rule[]): OrderKey[] => (r[0] ? [{ field: r[0].field, desc: goodDesc(r[0].field) }] : [{ field: 'roe_ann', desc: true }])

  useEffect(() => { if (meta?.ready && !order.length) setOrder(defOrder(rules)) }, [meta?.ready]) // eslint-disable-line react-hooks/exhaustive-deps
  // WHERE = 条件 + 行业 + 公式；ORDER BY = order；limit = 只看前 N 只。任一项变了 0.3 秒后重新查询
  useEffect(() => {
    if (!meta?.ready || !order.length && rules.length) return
    let stale = false
    const t = setTimeout(async () => {
      setBusy(true); setErr(null)
      try {
        const w = weights.filter(x => x.weight > 0)
        const o = w.length ? order : order.filter(x => x.field !== SCORE)
        const r = await api.post<typeof res>('/api/screener', { rules, industries: inds, expr: expr.trim() || null, order: o, limit, weights: w })
        if (!stale) setRes(r)
      } catch (e) { if (!stale) setErr((e as Error).message) } finally { if (!stale) setBusy(false) }
    }, 300)
    return () => { stale = true; clearTimeout(t) }
  }, [meta?.ready, rules, inds, expr, order, limit, weights])

  // 打分：有权重时排序第一位自动是「综合分 高→低」；权重清空时去掉
  const changeWeights = (w: Weight[]) => {
    setWeights(w)
    setOrder(o => (w.length ? (o.some(x => x.field === SCORE) ? o : [{ field: SCORE, desc: true }, ...o]) : o.filter(x => x.field !== SCORE)))
  }
  const applyAll = (r: Rule[], i: string[], x: string, o: OrderKey[], l: number | null, w: Weight[] = []) => {
    setRules(r); setInds(i); setExpr(x); setDraft(x); setShowExpr(!!x); setOrder(o); setLimit(l); setWeights(w)
  }
  const usePreset = (r: Rule[]) => applyAll(r, inds, expr, defOrder(r), limit)

  // 保存当前的过滤 + 排序 + 前几只；同名的覆盖（先确认）
  const [saving, setSaving] = useState(false)
  const save = async () => {
    const name = poolName.trim()
    if (!name) return
    const same = pools.data?.find(p => p.name === name)
    if (same && !window.confirm(`已有名为「${name}」的条件，要覆盖吗？`)) return
    try {
      await api.post('/api/pools', { name, rules, industries: inds, exclude_st: true, expr: expr.trim() || null, order, limit, weights })
      if (same) await api.del(`/api/pools/${same.pool_id}`)
      setPoolName(''); setSaving(false); pools.reload()
    } catch (e) { setErr((e as Error).message) }
  }
  const loadPool = (p: Pool) => applyAll(p.rules.rules, p.rules.industries, p.rules.expr ?? '',
    p.rules.order?.length ? p.rules.order : defOrder(p.rules.rules), p.rules.limit ?? null, p.rules.weights ?? [])
  const removePool = async (p: Pool) => {
    if (!window.confirm(`删除「${p.name}」？`)) return
    await api.del(`/api/pools/${p.pool_id}`); pools.reload()
  }
  const describe = (p: Pool) => [
    p.rules.rules.map(r => `${factorLabel(meta, r.field)}${r.min != null ? `≥${r.min}` : ''}${r.max != null ? `≤${r.max}` : ''}`).join(' · ') || '无条件',
    p.rules.industries.length ? p.rules.industries.join('/') : '',
    p.rules.expr ? `ƒ ${p.rules.expr}` : '',
    p.rules.weights?.length ? `打分 ${p.rules.weights.map(w => `${factorLabel(meta, w.field)}×${w.weight}`).join(' + ')}` : '',
    p.rules.order?.length ? `排序 ${p.rules.order.map(o => `${o.field === SCORE ? '综合分' : factorLabel(meta, o.field)}${o.desc ? '↓' : '↑'}`).join('、')}` : '',
    p.rules.limit ? `前 ${p.rules.limit} 只` : '',
  ].filter(Boolean).join(' · ')

  // 结果表：排名、股票、行业在前；之后是排序用的指标，再是筛选条件、公式里用到的指标。行的顺序由服务端按 order 排好
  const inExpr = Object.keys(meta?.factors ?? {}).filter(k => new RegExp(`\\b${k}\\b`).test(expr))
  const hasScore = !!res?.score_expr
  const picked = Array.from(new Set([...order.map(o => o.field).filter(f => f !== SCORE || hasScore), ...weights.map(w => w.field), ...rules.map(r => r.field), ...inExpr]))
  const used = picked.length ? picked : ['roe_ann', 'pe_ttm']
  const cols: Col[] = [
    { key: '_rank', label: '#', sortable: false, width: 44, render: r => <span className="text-faint">{r._rank}</span> },
    { key: 'name', label: '股票', width: 110, render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{shortCode(r.code)}</div></div> },
    { key: 'industry', label: '行业', render: r => <span className="text-muted">{r.industry ?? '—'}</span> },
    ...used.map(k => (k === SCORE
      ? { key: k, label: '综合分', align: 'right' as const, render: (r: Row) => <b>{fmt(r[k], 1)}</b> }
      : {
        key: k, label: factorLabel(meta, k), align: 'right' as const,
        render: (r: Row) => (meta?.factors[k]?.unit === '%' ? pct(r[k], 1) : fmt(r[k], k === 'emp_num' ? 0 : k === 'pe_ttm' ? 1 : 2)),
      })),
    { key: '_watch', label: '关注', sortable: false, width: 48, render: r => <StarButton on={watch.map.has(r.code)} onClick={() => watch.toggle(r.code, r.name)} /> },
  ]

  return (
    <>
      <PageHeader eyebrow="Screener" title="选股器"
        desc={`先用条件筛出股票，再决定谁排在前面；存下的条件可以直接回测。范围：${byMarket({ cn: '全 A 股（剔除 ST）', hk: '港股通综合 + A+H', us: '标普500 + 纳斯达克100' })}`} />

      {/* 上：筛选（每类条件一行）；下：结果，排序在结果表上方 */}
      <Card className="mb-4" title="筛选" extra={<button className="cursor-pointer text-[12px] text-muted hover:text-accent-text" onClick={() => applyAll([], [], '', [{ field: 'roe_ann', desc: true }], null, [])}>清空</button>}>
        <div className="space-y-2.5 text-[12px]">
          <Row label="模板">
            {PRESETS.map(p => <Chip key={p.name} title={p.desc} onClick={() => usePreset(p.rules)}>{p.name}</Chip>)}
            {!!pools.data?.length && <span className="mx-1 h-4 w-px bg-line" />}
            {pools.data?.map(p => (
              <span key={p.pool_id} className="inline-flex items-center rounded-full border border-accent/50 bg-accent-soft text-accent-text">
                <button className="cursor-pointer py-1 pr-1 pl-2.5 hover:underline" title={describe(p)} onClick={() => loadPool(p)}>{p.name}</button>
                <button className="cursor-pointer px-1 py-1 text-[11px] opacity-70 hover:opacity-100" title="用这个条件回测（每期按当时数据重新筛选；只用过滤条件）" onClick={() => nav(`/backtest?pool=${p.pool_id}`)}>回测</button>
                <button className="cursor-pointer py-1 pr-2 pl-0.5 opacity-60 hover:opacity-100" title="删除" onClick={() => removePool(p)}>×</button>
              </span>
            ))}
            {saving ? (
              <span className="inline-flex items-center gap-1">
                <input autoFocus className="field !h-7 w-[160px] text-[12px]" placeholder="起个名字，回车保存" value={poolName}
                  onChange={e => setPoolName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') save(); if (e.key === 'Escape') setSaving(false) }} />
                <button className="cursor-pointer text-faint hover:text-text" onClick={() => setSaving(false)}>取消</button>
              </span>
            ) : <button className="cursor-pointer px-1 text-accent-text hover:underline" title="保存条件、行业、公式、排序和前几只" onClick={() => setSaving(true)}>+ 保存当前</button>}
          </Row>
          <Row label="条件">
            {rules.map((r, i) => (
              <span key={i} className={box}>
                <FactorSelect className={bare} value={r.field} onChange={v => setRules(rs => rs.map((x, j) => (j === i ? { ...x, field: v } : x)))} />
                <input className="field num !h-6 w-16 !px-1.5 text-[12px]" placeholder="最小" defaultValue={r.min ?? ''} key={`${i}-${r.field}-min-${r.min}`}
                  onBlur={e => setRules(rs => rs.map((x, j) => (j === i ? { ...x, min: numOrNull(e.target.value) } : x)))}
                  onKeyDown={e => e.key === 'Enter' && e.currentTarget.blur()} />
                <span className="text-faint">~</span>
                <input className="field num !h-6 w-16 !px-1.5 text-[12px]" placeholder="最大" defaultValue={r.max ?? ''} key={`${i}-${r.field}-max-${r.max}`}
                  onBlur={e => setRules(rs => rs.map((x, j) => (j === i ? { ...x, max: numOrNull(e.target.value) } : x)))}
                  onKeyDown={e => e.key === 'Enter' && e.currentTarget.blur()} />
                <button className="cursor-pointer text-faint hover:text-up" title="删除" onClick={() => setRules(rs => rs.filter((_, j) => j !== i))}>×</button>
              </span>
            ))}
            <button className="cursor-pointer px-1 text-accent-text hover:underline" onClick={() => setRules(r => [...r, { field: 'roe_ann', min: null, max: null }])}>+ 条件</button>
          </Row>
          <Row label="行业">
            {inds.map(x => <Chip key={x} on onClick={() => setInds(v => v.filter(y => y !== x))}>{x} ×</Chip>)}
            <select className="field !h-7 w-auto text-[12px]" value="" onChange={e => e.target.value && setInds(x => (x.includes(e.target.value) ? x : [...x, e.target.value]))}>
              <option value="">{inds.length ? '+ 行业' : '全部行业'}</option>
              {meta?.industries?.filter(i => !inds.includes(i)).map(i => <option key={i}>{i}</option>)}
            </select>
          </Row>
          <Row label="打分">
            {weights.map((w, i) => (
              <span key={i} className={box}>
                <FactorSelect className={bare} value={w.field} onChange={v => changeWeights(weights.map((x, j) => (j === i ? { ...x, field: v, desc: goodDesc(v) } : x)))} />
                <span className="text-faint">权重</span>
                <input className="field num !h-6 w-12 !px-1.5 text-[12px]" defaultValue={w.weight} key={`${i}-${w.field}-${w.weight}`} title="相对权重，会自动换算成百分比"
                  onBlur={e => changeWeights(weights.map((x, j) => (j === i ? { ...x, weight: Math.max(0, +e.target.value || 0) } : x)))}
                  onKeyDown={e => e.key === 'Enter' && e.currentTarget.blur()} />
                <button className="cursor-pointer rounded px-1 text-accent-text hover:bg-surface-2" title="切换：越高越好 / 越低越好"
                  onClick={() => changeWeights(weights.map((x, j) => (j === i ? { ...x, desc: !x.desc } : x)))}>{w.desc ? '越高越好' : '越低越好'}</button>
                <button className="cursor-pointer text-faint hover:text-up" title="删除" onClick={() => changeWeights(weights.filter((_, j) => j !== i))}>×</button>
              </span>
            ))}
            <button className="cursor-pointer px-1 text-accent-text hover:underline"
              onClick={() => { const f = weights.length ? 'dividend_yield' : 'roe_ann'; changeWeights([...weights, { field: f, weight: 1, desc: goodDesc(f) }]) }}>
              {weights.length ? '+ 指标' : '+ 按多个指标加权打分排序'}
            </button>
            {weights.length > 0 && <ScoreFormula weights={weights} code={res?.score_expr ?? null} />}
          </Row>
          <Row label="公式">
            {showExpr || expr ? (
              <div className="w-full">
                <div className="flex items-center gap-1.5">
                  <input className="field num !h-7 min-w-0 flex-1 font-mono text-[12px]" value={draft} autoFocus={!expr}
                    placeholder="如 top(dividend_yield, 10)，或 (roe_ann > 15) and (dividend_yield > 3)；回车生效"
                    onChange={e => setDraft(e.target.value)} onBlur={() => setExpr(draft)} onKeyDown={e => e.key === 'Enter' && setExpr(draft)} />
                  <button className="cursor-pointer text-faint hover:text-up" title="去掉公式" onClick={() => { setExpr(''); setDraft(''); setShowExpr(false) }}>×</button>
                </div>
                <div className="mt-1"><FormulaExamples items={FILTER_EXAMPLES} onPick={e => { setDraft(e.expr); setExpr(e.expr) }} note="公式和上面的条件同时满足。“前几只”在全市场里取，再和条件求交集。" /></div>
              </div>
            ) : <button className="cursor-pointer px-1 pt-1 text-accent-text hover:underline" onClick={() => setShowExpr(true)}>+ 用公式过滤（高级）</button>}
          </Row>
        </div>
      </Card>

      <Card title={res ? `股票 · ${res.count} 只${res.shown < res.count ? `，显示前 ${res.shown} 只` : ''}` : '股票'}
        extra={<span className="text-[12px] text-faint">{busy ? '筛选中…' : res && `数据日期 ${res.date}`}</span>}>
        <div className="mb-3 flex flex-wrap items-center gap-1.5 text-[12px]">
          <span className="mr-1 text-muted" title="先按第 1 项排，相同的再按第 2 项。选指标时自动设成好的在前：PE、波动率等从低到高，其余从高到低">排序</span>
          {order.map((o, i) => (
            <span key={i} className={cx(box, 'pl-2')}>
              <span className="num text-faint">{i + 1}</span>
              {o.field === SCORE ? <span className="px-1 font-medium text-accent-text">综合分</span>
                : <FactorSelect className={bare} value={o.field} onChange={v => setOrder(os => os.map((x, j) => (j === i ? { field: v, desc: goodDesc(v) } : x)))} />}
              <button className="cursor-pointer rounded px-1 text-accent-text hover:bg-surface-2" title="切换方向"
                onClick={() => setOrder(os => os.map((x, j) => (j === i ? { ...x, desc: !x.desc } : x)))}>{o.desc ? '高→低' : '低→高'}</button>
              <button className="cursor-pointer text-faint hover:text-up" title="删除" onClick={() => setOrder(os => os.filter((_, j) => j !== i))}>×</button>
            </span>
          ))}
          {order.length < 5 && <button className="cursor-pointer px-1 text-accent-text hover:underline" onClick={() => setOrder(o => [...o, { field: 'roe_ann', desc: true }])}>+ 排序</button>}
          <span className="ml-auto text-muted">显示</span>
          <Segmented value={String(limit ?? 'all')} onChange={v => setLimit(v === 'all' ? null : +v)}
            options={[{ value: 'all', label: '全部' }, { value: '10', label: '前10' }, { value: '20', label: '前20' }, { value: '50', label: '前50' }, { value: '100', label: '前100' }]} />
        </div>
        {err && <ErrorBox error={err} />}
        {!res ? <Loading /> : res.count === 0 ? <div className="py-12 text-center text-[13px] text-faint">没有股票满足全部条件，试着放宽或删掉一个条件。</div>
          : <DataTable key={JSON.stringify(res.rows.slice(0, 3).map(r => r.code)) + res.count} cols={cols} rows={res.rows.map((r, i) => ({ ...r, _rank: i + 1 }))}
            maxHeight={720} frozen={2} onRowClick={r => nav(`/stock/${r.code}`)} />}
        <p className="mt-3 text-[11px] leading-relaxed text-faint">
          点一行打开个股看板，☆ 加入关注。单位：PE/PB 为倍数，其余为 %，成交额/市值为亿元{market === 'cn' && '，人均指标为万元/人'}。
          想按多个因子的综合分排，先在「公式因子」页保存公式，再在排序里选它。回测只用过滤条件，排序和前几只只用于这个页面。
        </p>
      </Card>
    </>
  )
}

/** 把权重显示成一行带格式的公式：综合分 = 40% × [ROE↑] + 30% × [PE↓] …；原始公式可展开查看、复制 */
function ScoreFormula({ weights, code }: { weights: Weight[]; code: string | null }) {
  const { meta } = useMeta()
  const ws = weights.filter(w => w.weight > 0)
  const total = ws.reduce((a, w) => a + w.weight, 0)
  if (!ws.length) return <div className="w-full text-faint">权重都为 0，不打分。</div>
  return (
    <div className="mt-1 w-full rounded-lg bg-surface-2/70 px-3 py-2 leading-loose">
      <span className="font-semibold">综合分</span><span className="mx-1.5 text-faint">=</span>
      {ws.map((w, i) => (
        <span key={i}>
          {i > 0 && <span className="mx-1.5 text-faint">+</span>}
          <b className="num text-accent-text">{fmt((w.weight / total) * 100, 0)}%</b>
          <span className="mx-1 text-faint">×</span>
          <span className="rounded-md border border-line bg-surface px-1.5 py-0.5" title={w.field}>
            {factorLabel(meta, w.field)}
            <span className={cx('ml-1 text-[11px]', w.desc ? 'text-up' : 'text-down')}>{w.desc ? '↑ 高好' : '↓ 低好'}</span>
          </span>
          <span className="ml-0.5 text-[11px] text-faint">排名</span>
        </span>
      ))}
      <div className="text-[11px] leading-relaxed text-faint">
        每个指标先换算成全市场百分位排名（0–1，好的一端为 1；没有数据记 0），按权重加权后乘 100，满分 100。排名在过滤前算，不随过滤条件变化。
        {code && <details className="inline"><summary className="ml-1 inline cursor-pointer text-accent-text">看公式</summary>
          <code className="mt-1 block font-mono text-[11.5px] break-all text-muted select-all">{code}</code>
          <span>可以复制到「公式因子」页保存，用来做因子分析或回测。</span></details>}
      </div>
    </div>
  )
}
