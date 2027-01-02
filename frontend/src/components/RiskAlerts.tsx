import { useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge, Button, Card, ErrorBox, Loading } from './ui'
import { useFetch } from '../lib/hooks'
import { api } from '../lib/api'
import { shortCode } from '../lib/format'

type Level = 'high' | 'mid' | 'low'
interface Alert { cat: string; level: Level; text: string; date: string | null }
interface RiskRow { code: string; name: string; level: number; alerts: Alert[]; note?: string }
interface RiskData {
  date: string | null; rows: RiskRow[]; cats: string[]; unsupported?: boolean; notice_days?: number
  fetched: { notice?: string | null; pledge?: string | null; opinion?: number }
}

const LV: Record<Level, { label: string; tone: 'up' | 'warn' | 'neutral' }> = {
  high: { label: '高', tone: 'up' }, mid: { label: '中', tone: 'warn' }, low: { label: '低', tone: 'neutral' },
}
const ROW_LV = ['', 'low', 'mid', 'high'] as const

/** 关注公司的风险警示：ST 与退市、财务恶化、股价与估值、公告与质押（仅 A 股） */
export function RiskAlerts({ watchKey }: { watchKey: string }) {
  const nav = useNavigate()
  const { data, error, reload } = useFetch<RiskData>(`/api/watch/risk?w=${encodeURIComponent(watchKey)}`)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [picked, setPicked] = useState<string | null>(null)   // 展开具体警示的公司
  const [lvSel, setLvSel] = useState<number | null>(null)   // 3 高 / 2 中 / 1 低 / 0 无警示
  const [catSel, setCatSel] = useState<string | null>(null)
  if (data?.unsupported) return null

  const refresh = async () => {
    setBusy(true); setMsg(null)
    try {
      const r = await api.post<{ errors: string[] }>('/api/watch/risk/refresh', {})
      setMsg(r.errors.length ? `部分失败：${r.errors.slice(0, 2).join('；')}` : '已更新公告、质押和审计意见')
      reload()
    } catch (e) { setMsg((e as Error).message) } finally { setBusy(false) }
  }

  // 先按类别筛：只保留该类警示，公司等级按剩下的警示重算；再按等级筛
  const LVN: Record<Level, number> = { high: 3, mid: 2, low: 1 }
  const rows = (data?.rows ?? []).map(r => {
    const alerts = catSel ? r.alerts.filter(a => a.cat === catSel) : r.alerts
    return { ...r, alerts, level: Math.max(0, ...alerts.map(a => LVN[a.level])) }
  })
  const count = (lv: number) => rows.filter(r => r.level === lv).length
  const catCount = (c: string) => (data?.rows ?? []).filter(r => r.alerts.some(a => a.cat === c)).length
  const flagged = rows.filter(r => r.level > 0 && (lvSel == null || r.level === lvSel))
  const clean = rows.filter(r => r.level === 0)
  const chip = (on: boolean, onClick: () => void, children: ReactNode) => (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={`cursor-pointer rounded-md transition ${on ? 'ring-2 ring-accent' : 'opacity-90 hover:opacity-100'}`}>{children}</button>
  )
  const fetchedText = data && (data.fetched.notice || data.fetched.pledge)
    ? `公告至 ${data.fetched.notice ?? '—'} · 质押 ${data.fetched.pledge ?? '—'}`
    : '公告、质押、审计意见尚未拉取'
  const current = flagged.find(r => r.code === picked)

  return (
    <Card className="mb-4" title="风险警示"
      extra={<div className="flex items-center gap-3 text-[12px] text-faint">
        <span>行情 {data?.date ?? '—'} · {fetchedText}</span>
        <Button variant="ghost" onClick={refresh} disabled={busy}>{busy ? '检查中…' : '检查新公告与质押'}</Button>
      </div>}>
      {error ? <ErrorBox error={error} /> : !data ? <Loading /> : (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px]">
            <span className="text-[12px] text-muted">等级</span>
            {([[3, 'up', '高风险'], [2, 'warn', '中风险'], [1, 'neutral', '低风险']] as const).map(([lv, tone, label]) =>
              <span key={lv}>{chip(lvSel === lv, () => setLvSel(lvSel === lv ? null : lv), <Badge tone={tone}>{label} {count(lv)}</Badge>)}</span>)}
            <span className="text-muted">无警示 {clean.length}</span>
            {msg && <span className="text-[12px] text-faint">· {msg}</span>}
          </div>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-[13px]">
            <span className="text-[12px] text-muted">类别</span>
            {data.cats.map(c => <span key={c}>{chip(catSel === c, () => setCatSel(catSel === c ? null : c), <Badge tone="accent">{c} {catCount(c)}</Badge>)}</span>)}
            {(lvSel != null || catSel) && <button className="cursor-pointer text-[12px] text-accent-text hover:underline" onClick={() => { setLvSel(null); setCatSel(null) }}>清除筛选</button>}
          </div>
          {flagged.length === 0 ? <div className="py-3 text-[13px] text-faint">{lvSel != null || catSel ? '没有符合筛选的公司。' : '关注的公司目前没有触发任何警示。'}</div> : (
            <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-5">
              {flagged.map(r => {
                const lv = ROW_LV[r.level] as Level
                // 每个类别取最严重的等级，用圆点颜色表示
                const cats = data.cats.map(c => [c, Math.max(0, ...r.alerts.filter(a => a.cat === c).map(a => LVN[a.level]))] as const).filter(([, n]) => n > 0)
                return (
                  <button key={r.code} type="button" aria-expanded={picked === r.code} onClick={() => setPicked(picked === r.code ? null : r.code)}
                    className={`cursor-pointer rounded-lg border px-3 py-2.5 text-left transition hover:bg-surface-2 ${picked === r.code ? 'border-accent ring-1 ring-accent' : 'border-line'}`}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">{r.name}</span>
                      <Badge tone={LV[lv].tone}>{LV[lv].label}</Badge>
                    </div>
                    <div className="num mt-0.5 text-[11px] text-faint">{shortCode(r.code)} · {r.alerts.length} 条</div>
                    <div className="mt-1.5 flex flex-wrap gap-x-2 gap-y-0.5 text-[11px] text-muted">
                      {cats.map(([c, n]) => <span key={c}><span className={n === 3 ? 'text-up' : n === 2 ? 'text-warn' : 'text-faint'}>●</span> {c}</span>)}
                    </div>
                  </button>
                )
              })}
            </div>
          )}
          {current && (
            <div className="mt-3 rounded-lg bg-surface-2/70 px-3.5 py-3">
              <div className="mb-1.5 flex items-center gap-2">
                <b>{current.name}</b><span className="num text-[11px] text-faint">{shortCode(current.code)}</span>
                <button className="cursor-pointer text-[12px] text-accent-text hover:underline" onClick={() => nav(`/stock/${current.code}`)}>个股看板 →</button>
                <button className="ml-auto cursor-pointer text-[12px] text-faint hover:text-text" onClick={() => setPicked(null)}>收起</button>
              </div>
              <ul className="space-y-1 text-[12.5px]">
                {current.alerts.map((a, i) => (
                  <li key={i} className="flex gap-2">
                    <span className={a.level === 'high' ? 'text-up' : a.level === 'mid' ? 'text-warn' : 'text-faint'}>●</span>
                    <span className="shrink-0 text-muted">{a.cat}</span>
                    <span className="min-w-0">{a.text}{a.date && <span className="num ml-1.5 text-faint">{a.date}</span>}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {clean.length > 0 && (
            <div className="mt-2 text-[12px] text-faint">无警示：{clean.map(r => r.name).join('、')}</div>
          )}
          <details className="mt-2 text-[11px] leading-relaxed text-faint">
            <summary className="cursor-pointer">规则说明</summary>
            <p className="mt-1">ST 与退市（已 ST、亏损且营收过低、净资产为负、审计非标、股价低于 1–2 元、流通市值低于 5 亿）；财务恶化（营收利润连续下滑、
            现金流为负或远低于利润、应收存货增速远超营收、短债超过现金）；股价与估值（20 日跌超 20%、距一年高点回撤超 40%、接近一年低点、
            波动骤增、PE 处近 5 年 95% 分位以上）；公告与质押（近 {data.notice_days ?? 180} 天公告标题关键词、质押比例 30% 以上）。阈值为经验值，仅作提醒。点卡片查看具体警示。</p>
          </details>
        </>
      )}
    </Card>
  )
}
