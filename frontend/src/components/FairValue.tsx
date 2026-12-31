import { useEffect, useState } from 'react'
import { Button, Segmented, cx } from './ui'
import { fmt, pct, shortCode } from '../lib/format'

type Metric = 'pe_ttm' | 'pb'
interface Part { current: number | null; per_share: number; floor_mult: number | null; peer_mult: number | null; group: string | null; n_peers: number }
export interface Fair { close: number | null; parts: Record<Metric, Part | null> }
export interface FairRule { floor_q: number; min_peers: number; gap_band: number }
export interface FairRow {
  code: string; name: string; fair: Fair | null; val_metric: Metric | null; fair_pe: number | null; fair_pb: number | null
}
type Changes = { val_metric?: Metric; fair_pe?: number | null; fair_pb?: number | null }

const LABEL: Record<Metric, string> = { pe_ttm: 'PE', pb: 'PB' }

/** 实际使用的指标：公司自己选的，未选时跟随看板；选 PE 但亏损时改用 PB（与四象限一致） */
function pick(r: FairRow, board: Metric): { sel: Metric; used: Metric | null } {
  const sel = r.val_metric ?? board
  const ok = (m: Metric) => !!r.fair?.parts[m]
  return { sel, used: ok(sel) ? sel : sel === 'pe_ttm' && ok('pb') ? 'pb' : null }
}

function Row({ r, board, rule, onSave }: { r: FairRow; board: Metric; rule: FairRule; onSave: (c: Changes) => Promise<unknown> }) {
  const { sel, used } = pick(r, board)
  const p = used ? r.fair!.parts[used]! : null
  const key = used === 'pb' ? 'fair_pb' : 'fair_pe'
  const saved = used === 'pb' ? r.fair_pb : r.fair_pe
  const [draft, setDraft] = useState<number | null>(saved)
  useEffect(() => setDraft(saved), [saved, used])
  const dec = used === 'pb' ? 2 : 1
  const mult = draft ?? p?.peer_mult ?? null
  const close = r.fair?.close ?? null
  const floor = p?.floor_mult != null ? p.per_share * p.floor_mult : null
  const fair = p && mult != null ? p.per_share * mult : null
  const gap = close != null && fair ? (close / fair - 1) * 100 : null
  const verdict = gap == null ? null : gap <= -rule.gap_band ? '低估' : gap >= rule.gap_band ? '高估' : '合理'
  // 拉条范围：覆盖底裤倍数、当前倍数、行业中枢和已存的值，两端各留余量
  const pts = [p?.floor_mult, p?.current, p?.peer_mult, saved].filter((x): x is number => x != null && x > 0)
  const step = used === 'pb' ? 0.01 : 0.1
  const lo = pts.length ? Math.max(step, +(Math.min(...pts) * 0.5).toFixed(dec)) : 0
  const hi = pts.length ? +(Math.max(...pts) * 2).toFixed(dec) : 1
  const commit = () => { if (draft !== saved) onSave({ [key]: draft }) }

  return (
    <div className="grid grid-cols-[minmax(7rem,1fr)_auto_minmax(5rem,0.7fr)_minmax(14rem,2fr)_minmax(5.5rem,0.8fr)] items-center gap-4 border-b border-line/70 py-3">
      <div><div className="font-medium">{r.name}</div><div className="num text-[11px] text-faint">{shortCode(r.code)}</div></div>
      <div>
        <Segmented value={sel} onChange={v => onSave({ val_metric: v })} options={[{ value: 'pe_ttm', label: 'PE' }, { value: 'pb', label: 'PB' }]} />
        {used !== sel && <div className="mt-1 text-[11px] text-warn">{used ? '亏损，改用 PB' : `${LABEL[sel]} 无效`}</div>}
      </div>
      <div className="num text-right text-[15px] font-semibold text-down">{fmt(floor)}</div>
      <div>
        {!p || mult == null ? <span className="text-faint">缺数据</span> : <>
          <div className="flex items-baseline justify-between gap-2">
            <span className="num text-[15px] font-semibold">{fmt(fair)}</span>
            <span className="text-[11px] text-muted">合理 {LABEL[used!]} <b className="num">{fmt(mult, dec)}</b>{draft != null && ' · 手动'}</span>
          </div>
          <input type="range" className="mt-1 w-full accent-[var(--accent)]" min={lo} max={hi} step={step} value={mult}
            aria-label={`${r.name} 合理 ${LABEL[used!]}`}
            onChange={e => setDraft(+e.target.value)} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
          <div className="flex items-center justify-between text-[11px] text-faint">
            <span>当前 {fmt(p.current, dec)} · 行业整体 {fmt(p.peer_mult, dec)}</span>
            {draft != null && <button className="cursor-pointer text-accent-text hover:underline" onClick={() => { setDraft(null); onSave({ [key]: null }) }}>恢复行业值</button>}
          </div>
        </>}
      </div>
      <div className="text-right">
        <div className={cx('num text-[15px] font-semibold', verdict === '低估' && 'text-down', verdict === '高估' && 'text-up')}>{pct(gap, 1, true)}</div>
        {verdict && <div className="text-[11px] text-muted">{verdict}</div>}
      </div>
    </div>
  )
}

/** 关注看板工具栏上的按钮，点开后在弹窗里看和调整各家公司的估值 */
export function FairValueButton({ rows, board, rule, years, date, onSave }: {
  rows: FairRow[]; board: Metric; rule: FairRule; years: number; date: string | null
  onSave: (code: string, c: Changes) => Promise<unknown>
}) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [open])
  return (
    <>
      <Button variant="ghost" onClick={() => setOpen(true)}>估值 · 底裤价 / 合理价</Button>
      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-6" onMouseDown={e => { if (e.target === e.currentTarget) setOpen(false) }}>
          <div role="dialog" aria-modal="true" aria-label="估值" className="card my-8 w-full max-w-5xl px-6 py-5">
            <div className="mb-2 flex items-center justify-between">
              <div className="text-[15px] font-semibold">估值 · {rows.length} 家 <span className="text-[12px] font-normal text-faint">数据 {date ?? '—'}</span></div>
              <Button variant="ghost" onClick={() => setOpen(false)}>关闭</Button>
            </div>
            <div className="grid grid-cols-[minmax(7rem,1fr)_auto_minmax(5rem,0.7fr)_minmax(14rem,2fr)_minmax(5.5rem,0.8fr)] gap-4 border-b border-line pb-2 text-[12px] text-muted">
              <span>股票</span><span>估值指标</span><span className="text-right">底裤价</span><span>合理价（拖动调整，自动保存）</span><span className="text-right">差额比率</span>
            </div>
            {rows.map(r => <Row key={r.code} r={r} board={board} rule={rule} onSave={c => onSave(r.code, c)} />)}
            <p className="mt-3 text-[12px] leading-relaxed text-faint">
              每股收益 = 现价 ÷ PE(TTM)，每股净资产 = 现价 ÷ PB。底裤价 = 每股数据 × 自身近 {years} 年该指标的 {rule.floor_q}% 分位（历史不足一年时没有）。
              合理价 = 每股数据 × 合理倍数，默认取同行业整体估值（总流通市值 ÷ 总利润或总净资产，同行业不足 {rule.min_peers} 家时用行业大类或全市场），拖动后保存你的倍数。
              差额比率 = 现价 ÷ 合理价 − 1，≤ −{rule.gap_band}% 低估，≥ +{rule.gap_band}% 高估。指标选择与四象限图共用。
            </p>
          </div>
        </div>
      )}
    </>
  )
}
