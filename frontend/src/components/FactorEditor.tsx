import { useEffect, useState } from 'react'
import { Button, Card, ErrorBox, Field, Segmented } from './ui'
import { FactorSelect, FormulaInput } from './FactorSelect'
import { FormulaExamples, SCORE_EXAMPLES } from './FormulaExamples'
import { api } from '../lib/api'
import { useMeta } from '../lib/meta'

export interface Draft { expr: string; better: 'high' | 'low' }
interface Term { factor: string; weight: string }

/** 修改因子：按权重组合，或直接写公式。只试算，点保存才会生成新的公式因子；内置因子不会被改动 */
export function FactorEditor({ factor, draft, onRun, onClose, onSaved }: {
  factor: string; draft: Draft | null; onRun: (d: Draft) => void; onClose: () => void; onSaved: (name: string) => void
}) {
  const { meta, reload } = useMeta()
  const own = meta?.factors[factor]
  const [mode, setMode] = useState<'mix' | 'formula'>(own?.expr || draft ? 'formula' : 'mix')
  const [terms, setTerms] = useState<Term[]>([{ factor, weight: '1' }])
  const [expr, setExpr] = useState(draft?.expr ?? own?.expr ?? factor)
  const [better, setBetter] = useState<'high' | 'low'>(draft?.better ?? own?.better ?? 'high')
  const [add, setAdd] = useState('roe_ann')
  const [name, setName] = useState(own?.expr ? factor : '')
  const [label, setLabel] = useState(own?.expr ? own.label : '')
  const [check, setCheck] = useState<{ ok: boolean; error?: string; coverage?: number; n?: number; is_bool?: boolean } | null>(null)
  const [err, setErr] = useState<string | null>(null)

  // 标准化后按各自方向加权："越小越好"的因子自动取负，合成分越大越好
  const bad = terms.some(t => !(Math.abs(+t.weight) > 0))
  const mixed = terms.map((t, i) => {
    const w = +t.weight * (meta?.factors[t.factor]?.better === 'low' ? -1 : 1)
    return `${i ? (w < 0 ? ' - ' : ' + ') : w < 0 ? '-' : ''}${Math.abs(w)} * zscore(${t.factor})`
  }).join('')
  const cur: Draft = mode === 'mix' ? { expr: mixed, better: 'high' } : { expr: expr.trim(), better }
  // 分组至少要有几十只股票，且分数要有高低之分
  const few = check?.ok && (check.is_bool || (check.coverage ?? 0) < 30)
  const valid = mode === 'mix' ? !bad && terms.length > 0 : !!cur.expr

  useEffect(() => {
    if (!valid) { setCheck(null); return }
    const t = setTimeout(() => { api.post<typeof check>('/api/formulas/validate', { expr: cur.expr }).then(setCheck).catch(e => setCheck({ ok: false, error: (e as Error).message })) }, 400)
    return () => clearTimeout(t)
  }, [cur.expr, valid]) // eslint-disable-line react-hooks/exhaustive-deps

  const switchMode = (m: 'mix' | 'formula') => {
    if (m === 'formula' && mode === 'mix' && !bad) { setExpr(mixed); setBetter('high') }
    setMode(m)
  }
  const save = async () => {
    setErr(null)
    if (meta?.factors[name]?.expr && !window.confirm(`已有名为 ${name} 的公式因子，要覆盖吗？用到它的股票池和回测会改用新公式。`)) return
    try {
      await api.post('/api/formulas', { name, label: label || name, ...cur })
      reload(); onSaved(name)
    } catch (e) { setErr((e as Error).message) }
  }
  return (
    <Card title="修改因子" extra={<div className="flex items-center gap-2"><Segmented value={mode} onChange={switchMode} options={[{ value: 'mix', label: '按权重组合' }, { value: 'formula', label: '写公式' }]} /><Button variant="ghost" className="h-8" onClick={onClose}>关闭</Button></div>}>
      {mode === 'mix' ? (
        <div className="space-y-2">
          {terms.map((t, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2 text-[13px]">
              <FactorSelect className="w-[220px]" value={t.factor} aria-label={`因子 ${i + 1}`} onChange={v => setTerms(x => x.map((y, k) => (k === i ? { ...y, factor: v } : y)))} />
              <label className="flex items-center gap-1.5 text-muted">权重<input className="field num w-20" inputMode="decimal" aria-label={`权重 ${i + 1}`} value={t.weight} onChange={e => setTerms(x => x.map((y, k) => (k === i ? { ...y, weight: e.target.value } : y)))} /></label>
              <span className="text-[12px] text-faint">{meta?.factors[t.factor]?.better === 'low' ? '越小越好，已自动取负' : '越大越好'}</span>
              {terms.length > 1 && <button className="cursor-pointer text-faint hover:text-up" aria-label={`删除因子 ${i + 1}`} onClick={() => setTerms(x => x.filter((_, k) => k !== i))}>×</button>}
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2">
            <FactorSelect className="w-[220px]" value={add} aria-label="要加入的因子" onChange={setAdd} />
            <Button variant="ghost" disabled={terms.some(t => t.factor === add)} onClick={() => setTerms(x => [...x, { factor: add, weight: '1' }])}>+ 加入</Button>
          </div>
          <p className="text-[12px] text-faint">每个因子先标准化再加权，合成分越大越好；权重填负数表示反向。任一因子缺数据的股票不参与。公式：<code className="font-mono">{bad ? '权重须为非零数字' : mixed}</code></p>
        </div>
      ) : (
        <div className="space-y-2">
          <FormulaInput value={expr} onChange={setExpr} rows={2} placeholder="例如：rank(ep) - rank(ah_premium)" />
          <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted">方向<Segmented value={better} onChange={setBetter} options={[{ value: 'high', label: '越大越好' }, { value: 'low', label: '越小越好' }]} />
            <FactorSelect className="w-[200px]" value={add} aria-label="插入因子" onChange={setAdd} /><Button variant="ghost" className="h-8" onClick={() => setExpr(e => `${e}${e && !e.endsWith(' ') ? ' ' : ''}${add}`)}>插入</Button>
            <span className="text-faint">可用 rank、zscore、top、行业内排名等函数，完整说明见「公式因子」页</span></div>
          <FormulaExamples items={SCORE_EXAMPLES} onPick={e => { setExpr(e.expr); setBetter(e.better ?? 'high') }} note="想只买前 5 / 前 10 只：这里照常写打分公式，试算后看下方的「只买前几只」和「分组股票」里的前 5、前 10。" />
        </div>
      )}
      <div className="mt-2 min-h-5 text-[12px]">{check && valid && (check.ok ? <span className={few ? 'text-warn' : 'text-down'}>✓ 有效，最新一天有 {check.coverage} / {check.n} 只股票有值{few && (check.is_bool ? '。但结果只有 1 和 0，没有高低之分，不能分组试算；它适合填到选股器或回测的「过滤公式」' : '。股票太少，不能分组试算')}</span> : <span className="text-up">✗ {check.error}</span>)}</div>
      <div className="mt-2 flex flex-wrap items-end gap-3 border-t border-line pt-3">
        <Button disabled={!valid || !check?.ok || few} onClick={() => onRun(cur)}>试算</Button>
        <span className="h-6 border-l border-line" />
        <Field label="标识名（小写英文）" className="w-[160px]"><input className="field font-mono" value={name} placeholder="my_factor" onChange={e => setName(e.target.value.toLowerCase())} /></Field>
        <Field label="显示名称" className="w-[160px]"><input className="field" value={label} placeholder="我的因子" onChange={e => setLabel(e.target.value)} /></Field>
        <Button variant="ghost" disabled={!valid || !check?.ok || !name} onClick={save}>保存为公式因子</Button>
      </div>
      {err && <div className="mt-2"><ErrorBox error={err} /></div>}
    </Card>
  )
}
