import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { EChartsOption } from 'echarts'
import { Badge, Button, Card, Empty, ErrorBox, Loading, PageHeader, Segmented, Stat, cx } from '../components/ui'
import { Chart, axisStyle } from '../components/Chart'
import { DataTable, type Col } from '../components/DataTable'
import { api } from '../lib/api'
import { useFetch } from '../lib/hooks'
import { useColors } from '../lib/theme'
import { fmt, pct, shortCode, trendClass } from '../lib/format'

interface Check { label: string; ok: boolean | null; detail: string }
interface Notice { date: string; title: string; art_code: string; tags: string[] }
interface Quarter { period: string; single_profit: number | null; profit_ok: boolean; roe: number | null; roe_ok: boolean }
interface Excerpt { art_code: string; notice_date: string; title: string; excerpt: string }
interface Stock {
  pledge: number | null; restructure: string | null; st_types: string[]; has_forecast: boolean
  texts: { reason?: Excerpt; occupy?: Excerpt; investor?: Excerpt }
  code: string; name: string; industry: string | null; sector: string; close: number; float_mv: number | null
  pe_ttm: number | null; pb: number | null; period: string; ytd_np: number | null; ytd_np_yoy: number | null
  roe: number | null; bps: number | null; profit_streak: number; roe_streak: number; st_since: string | null; st_years: number | null
  last_event: Record<string, string>
  level: number; removal_date: string | null; reasons: string[]; checks: Check[]; tags: string[]; notices: Notice[]; quarters: Quarter[]
}
interface Data { date: string; rows: Stock[]; synced_at: string | null }

const LEVELS: Record<number, { label: string; tone: 'up' | 'warn' | 'accent' | 'neutral'; desc: string }> = {
  4: { label: '退市高危', tone: 'up', desc: '股价<1.5、流通市值<6亿、净资产为负或审计无法表示/否定' },
  3: { label: '*ST', tone: 'warn', desc: '退市风险警示' },
  2: { label: 'ST·有问题', tone: 'accent', desc: '亏损、审计非标、立案或资金占用' },
  1: { label: 'ST', tone: 'neutral', desc: '其他风险警示，未见上述问题' },
}
const ONE_YEAR_TAGS = ['立案处罚', '资金占用担保']
/** 近一年处罚、占用类公告的最近一次：类型 + 日期（类型按标题判断） */
const kindOf = (title: string, tag: string) => (tag === '资金占用担保' ? (/担保/.test(title) && !/占用/.test(title) ? '违规担保' : '资金占用')
  : /决定书/.test(title) ? '处罚决定' : /事先告知/.test(title) ? '处罚事先告知' : /立案/.test(title) ? '立案' : '处罚')
const lastEvents = (r: Stock) => ONE_YEAR_TAGS.filter(t => r.last_event?.[t]).map(t => {
  const n = r.notices.find(x => x.tags.includes(t))
  return { tag: t, date: r.last_event[t], kind: n ? kindOf(n.title, t) : t, title: n?.title ?? '' }
})
const passed = (r: Stock) => r.checks.filter(c => c.ok).length
const failed = (r: Stock) => r.checks.filter(c => c.ok === false).length

/** 可用来过滤和排序的数值指标。better 是"好的方向"，选作排序时默认把好的排前面 */
const NUMS: Record<string, { label: string; unit: string; better: 'high' | 'low'; get: (r: Stock) => number | null; digits?: number }> = {
  failed: { label: '摘帽条件未过数', unit: '项', better: 'low', get: failed, digits: 0 },
  passed: { label: '摘帽条件通过数', unit: '项', better: 'high', get: passed, digits: 0 },
  profit_streak: { label: '利润连续改善', unit: '季', better: 'high', get: r => r.profit_streak, digits: 0 },
  roe_streak: { label: 'ROE 连续改善', unit: '季', better: 'high', get: r => r.roe_streak, digits: 0 },
  ytd_np: { label: '累计归母净利润', unit: '亿', better: 'high', get: r => (r.ytd_np == null ? null : r.ytd_np / 1e8) },
  ytd_np_yoy: { label: '利润同比', unit: '%', better: 'high', get: r => r.ytd_np_yoy, digits: 0 },
  roe: { label: '累计 ROE', unit: '%', better: 'high', get: r => r.roe, digits: 1 },
  pb: { label: 'PB', unit: '倍', better: 'low', get: r => r.pb },
  pe_ttm: { label: 'PE', unit: '倍', better: 'low', get: r => r.pe_ttm, digits: 1 },
  pledge: { label: '质押比例', unit: '%', better: 'low', get: r => r.pledge, digits: 1 },
  close: { label: '股价', unit: '元', better: 'high', get: r => r.close },
  float_mv: { label: '流通市值', unit: '亿', better: 'high', get: r => r.float_mv, digits: 1 },
  st_years: { label: '戴帽年数', unit: '年', better: 'low', get: r => r.st_years, digits: 1 },
}
/** 是/否类条件 */
const FLAGS: Record<string, { label: string; test: (r: Stock, watch: string[]) => boolean }> = {
  noProbe: { label: '无立案处罚', test: r => !r.tags.includes('立案处罚') },
  noDelist: { label: '无终止上市提示', test: r => !r.tags.includes('终止上市风险') },
  noOccupy: { label: '无占用/违规担保', test: r => !r.tags.includes('资金占用担保') },
  restructure: { label: '重整', test: r => r.tags.includes('重整') },
  removal: { label: '已公告摘帽', test: r => !!r.removal_date },
  forecast: { label: '有年报业绩预告', test: r => r.has_forecast },
  watch: { label: '我的关注', test: (r, w) => w.includes(r.code) },
}

interface Rule { field: string; min: number | null; max: number | null }
interface OrderKey { field: string; desc: boolean }
interface Screen { levels: number[]; sectors: string[]; flags: string[]; rules: Rule[]; order: OrderKey[]; limit: number | null }
const DEFAULT_ORDER: OrderKey[] = [{ field: 'failed', desc: false }, { field: 'profit_streak', desc: true }]
const EMPTY: Screen = { levels: [], sectors: [], flags: [], rules: [], order: DEFAULT_ORDER, limit: null }
const PRESETS: { name: string; desc: string; s: Screen }[] = [
  { name: '摘帽在望', desc: '非退市高危 · 摘帽条件无未过 · 累计盈利 · 无立案和终止上市公告', s: { ...EMPTY, levels: [1, 2, 3], flags: ['noProbe', 'noDelist'],
    rules: [{ field: 'failed', min: null, max: 0 }, { field: 'ytd_np', min: 0, max: null }] } },
  { name: '业绩连续改善', desc: '利润连续改善 ≥3 季 · 累计盈利 · 无立案', s: { ...EMPTY, flags: ['noProbe'],
    rules: [{ field: 'profit_streak', min: 3, max: null }, { field: 'ytd_np', min: 0, max: null }],
    order: [{ field: 'profit_streak', desc: true }, { field: 'ytd_np_yoy', desc: true }] } },
  { name: '重整题材', desc: '公告里有重整 · 无立案，按未过条件少的排前', s: { ...EMPTY, flags: ['restructure', 'noProbe'] } },
  { name: '低估值有盈利', desc: '非退市高危 · PB 0–1.5 · 累计盈利，按 PB 从低到高', s: { ...EMPTY, levels: [1, 2, 3],
    rules: [{ field: 'pb', min: 0, max: 1.5 }, { field: 'ytd_np', min: 0, max: null }], order: [{ field: 'pb', desc: false }] } },
  { name: '避开退市雷', desc: '非退市高危 · 股价≥2元 · 质押≤30% · 无立案、终止上市、占用公告', s: { ...EMPTY, levels: [1, 2, 3],
    flags: ['noProbe', 'noDelist', 'noOccupy'], rules: [{ field: 'close', min: 2, max: null }, { field: 'pledge', min: null, max: 30 }] } },
  { name: '已公告摘帽', desc: '已发撤销风险警示暨停复牌公告，名称还没更新', s: { ...EMPTY, flags: ['removal'] } },
]

const WATCH_KEY = 'st-watch'
const READ_KEY = 'st-watch-read'        // 已读公告
const CHECKED_KEY = 'st-watch-checked'  // 上次自动检查时间
const SCREENS_KEY = 'st-screens'        // 保存的筛选条件
const readList = <T = string,>(key: string): T[] => {
  try { return JSON.parse(localStorage.getItem(key) ?? '[]') } catch { return [] }
}
const save = (key: string, value: unknown) => {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* ignore */ }
}
const link = (code: string, art: string) => `https://data.eastmoney.com/notices/detail/${code.slice(3)}/${art}.html`
const numOrNull = (s: string) => (s.trim() === '' || Number.isNaN(+s) ? null : +s)
const toggle = <T,>(xs: T[], x: T) => (xs.includes(x) ? xs.filter(y => y !== x) : [...xs, x])

function apply(all: Stock[], s: Screen, watch: string[], q: string): Stock[] {
  const rows = all.filter(r =>
    (!s.levels.length || s.levels.includes(r.level)) && (!s.sectors.length || s.sectors.includes(r.sector))
    && s.flags.every(f => FLAGS[f]?.test(r, watch) ?? true)
    && s.rules.every(x => {
      const v = NUMS[x.field]?.get(r)
      return v != null && (x.min == null || v >= x.min) && (x.max == null || v <= x.max)
    })
    && (!q || r.code.includes(q) || r.name.includes(q) || !!r.industry?.includes(q)))
  // 多键排序，缺值排最后，全部相同时按代码
  rows.sort((a, b) => {
    for (const o of s.order) {
      const x = NUMS[o.field]?.get(a), y = NUMS[o.field]?.get(b)
      if (x == null && y == null) continue
      if (x == null) return 1
      if (y == null) return -1
      if (x !== y) return o.desc ? y - x : x - y
    }
    return a.code.localeCompare(b.code)
  })
  return s.limit ? rows.slice(0, s.limit) : rows
}

const range = (r: Rule) => (r.min != null && r.max != null ? `${r.min}–${r.max}` : r.min != null ? `≥ ${r.min}` : r.max != null ? `≤ ${r.max}` : '有值')
function describe(s: Screen): string[] {
  const where = [
    ...(s.levels.length ? [`警示 ${s.levels.map(l => LEVELS[l].label).join('/')}`] : []),
    ...(s.sectors.length ? [`行业 ${s.sectors.join('/')}`] : []),
    ...s.flags.map(f => FLAGS[f]?.label).filter(Boolean),
    ...s.rules.map(r => `${NUMS[r.field]?.label} ${range(r)}`),
  ]
  return [
    where.length ? where.join(' 且 ') : '全部 ST 公司',
    s.order.length ? `按 ${s.order.map(o => `${NUMS[o.field]?.label}${o.desc ? '从高到低' : '从低到高'}`).join('，再按 ')}` : '按代码',
    s.limit ? `取前 ${s.limit} 只` : '全部显示',
  ]
}

const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="grid grid-cols-[40px_1fr] items-start gap-2">
    <span className="pt-1.5 font-medium text-muted">{label}</span>
    <div className="flex flex-wrap items-center gap-1.5">{children}</div>
  </div>
)
const Chip = ({ on, onClick, children, title }: { on: boolean; onClick: () => void; children: React.ReactNode; title?: string }) => (
  <button onClick={onClick} aria-pressed={on} title={title}
    className={cx('cursor-pointer rounded-full border px-2.5 py-1 text-[12px] transition',
      on ? 'border-accent bg-accent-soft text-accent-text' : 'border-line text-muted hover:border-accent hover:bg-surface-2')}>{children}</button>
)

export default function StBoard() {
  const { data, error, loading, reload } = useFetch<Data>('/api/st/board')
  const [s, setS] = useState<Screen>(EMPTY)
  const set = (p: Partial<Screen>) => setS(x => ({ ...x, ...p }))
  const [q, setQ] = useState('')
  const [picked, setPicked] = useState('')
  const [watch, setWatch] = useState(() => readList(WATCH_KEY))
  const [read, setRead] = useState(() => readList(READ_KEY))
  const [screens, setScreens] = useState(() => readList<{ name: string; s: Screen }>(SCREENS_KEY))
  const [saving, setSaving] = useState(false)
  const [saveName, setSaveName] = useState('')
  const [checking, setChecking] = useState(false)
  const [checkMsg, setCheckMsg] = useState('')
  const autoChecked = useRef(false)

  const check = async () => {
    setChecking(true); setCheckMsg('')
    try {
      const res = await api.post<{ errors: string[] }>('/api/st/refresh', { codes: watch.slice(0, 50) })
      save(CHECKED_KEY, Date.now())
      setCheckMsg(res.errors.length ? `${res.errors.length} 只拉取失败` : '已检查')
      reload()
    } catch (e) { setCheckMsg((e as Error).message) } finally { setChecking(false) }
  }
  // 打开页面时，距上次检查超过 6 小时就自动拉一次关注股公告
  useEffect(() => {
    if (autoChecked.current || !data || !watch.length) return
    autoChecked.current = true
    if (Date.now() - Number(localStorage.getItem(CHECKED_KEY) ?? 0) > 6 * 3600e3) check()
  }, [data])  // eslint-disable-line react-hooks/exhaustive-deps

  const toggleWatch = (code: string) => {
    const next = toggle(watch, code)
    setWatch(next); save(WATCH_KEY, next)
  }
  const saveScreen = () => {
    const name = saveName.trim()
    if (!name) return
    if (screens.some(x => x.name === name) && !window.confirm(`已有名为「${name}」的条件，要覆盖吗？`)) return
    const next = [...screens.filter(x => x.name !== name), { name, s }]
    setScreens(next); save(SCREENS_KEY, next); setSaving(false); setSaveName('')
  }
  const removeScreen = (name: string) => {
    if (!window.confirm(`删除「${name}」？`)) return
    const next = screens.filter(x => x.name !== name)
    setScreens(next); save(SCREENS_KEY, next)
  }

  const all = useMemo(() => data?.rows ?? [], [data])
  const rows = useMemo(() => apply(all, s, watch, q), [all, s, watch, q])
  const total = useMemo(() => apply(all, { ...s, limit: null }, watch, q).length, [all, s, watch, q])
  const sectors = useMemo(() => {
    const n = new Map<string, number>()
    for (const r of all) n.set(r.sector, (n.get(r.sector) ?? 0) + 1)
    return [...n].sort((a, b) => b[1] - a[1])
  }, [all])
  const goodDesc = (f: string) => NUMS[f].better === 'high'

  // 结果表：排名、股票、行业、警示在前；之后是排序和条件用到的指标，再是常看的几列
  const used = Array.from(new Set([...s.order.map(o => o.field), ...s.rules.map(r => r.field)]))
  const rest = ['failed', 'profit_streak', 'ytd_np', 'ytd_np_yoy', 'pb', 'pledge'].filter(k => !used.includes(k))
  const numCol = (k: string): Col => ({
    key: k, label: `${NUMS[k].label}${NUMS[k].unit === '%' || NUMS[k].unit === '倍' ? '' : `(${NUMS[k].unit})`}`, align: 'right',
    render: r => {
      const v = NUMS[k].get(r as Stock)
      if (k === 'failed') return <span className={cx(!!v && 'text-warn')}>{v} / {(r as Stock).checks.length}</span>
      if (NUMS[k].unit === '%') return <span className={k === 'ytd_np_yoy' ? trendClass(v) : cx(k === 'pledge' && (v ?? 0) >= 30 && 'text-warn')}>{pct(v, NUMS[k].digits ?? 1, k === 'ytd_np_yoy')}</span>
      return <span className={cx(k === 'ytd_np' && (v ?? 0) < 0 && 'text-down')}>{fmt(v, NUMS[k].digits ?? 2)}</span>
    },
  })
  const cols: Col[] = [
    { key: '_rank', label: '#', sortable: false, width: 40, render: r => <span className="text-faint">{r._rank}</span> },
    { key: 'name', label: '股票', width: 110, render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{shortCode(r.code)}</div></div> },
    { key: 'industry', label: '行业', render: r => <div><div>{r.sector}</div><div className="text-[11px] text-faint">{r.industry ?? '—'}</div></div> },
    { key: 'level', label: '警示程度', render: r => <span title={r.reasons.join('、')} className="flex gap-1">
      <Badge tone={LEVELS[r.level].tone}>{LEVELS[r.level].label}</Badge>
      {r.removal_date && <Badge tone="down">已公告摘帽</Badge>}</span> },
    { key: '_events', label: '近一年处罚/占用', sortable: false, render: r => {
      const xs = lastEvents(r as Stock)
      return xs.length ? <span className="flex flex-col items-start gap-0.5">{xs.map(x => (
        <span key={x.tag} title={x.title} className="whitespace-nowrap"><Badge tone="warn">{x.kind}</Badge> <span className="num text-muted">{x.date}</span></span>))}</span>
        : <span className="text-faint">无</span>
    } },
    ...used.map(numCol),
    ...rest.map(numCol),
    { key: 'restructure', label: '重整阶段', render: r => r.restructure ?? <span className="text-faint">—</span> },
    { key: 'tags', label: '其他公告', sortable: false, render: r => (
      <span className="flex gap-1">{(r.tags as string[]).filter(t => !['业绩预告', '风险警示', ...ONE_YEAR_TAGS].includes(t)).map(t => (
        <Badge key={t} tone={t === '重整' || t === '摘帽进展' ? 'accent' : 'warn'}>{t}</Badge>))}</span>) },
    { key: 'st_types', label: '公告写明的原因', sortable: false, render: r => (r.st_types.length ? r.st_types.join('、') : <span className="text-faint">{r.texts.reason ? '已摘录，未归类' : '暂无摘录'}</span>) },
    { key: '_watch', label: '关注', width: 48, sortable: false, render: r => (
      <button onClick={e => { e.stopPropagation(); toggleWatch(r.code) }} aria-label="关注" aria-pressed={watch.includes(r.code)}
        className={cx('cursor-pointer text-[15px]', watch.includes(r.code) ? 'text-warn' : 'text-faint')}>
        {watch.includes(r.code) ? '★' : '☆'}
      </button>) },
  ]

  const since = new Date(Date.now() - 30 * 86400e3).toISOString().slice(0, 10)
  const alerts = all.filter(r => watch.includes(r.code))
    .flatMap(r => r.notices.filter(n => n.date >= since && !read.includes(n.art_code)).map(n => ({ ...n, code: r.code, name: r.name })))
    .sort((a, b) => b.date.localeCompare(a.date))
  const markRead = (arts: string[]) => {
    const next = [...read, ...arts].slice(-2000)
    setRead(next); save(READ_KEY, next)
  }
  const current = all.find(r => r.code === picked)

  return (
    <>
      <PageHeader eyebrow="Special Treatment" title="ST 看板"
        desc="快速找出值得研究的 ST 公司：先筛掉退市风险大的，再把摘帽条件最接近、业绩改善最多的排在前面。" />
      {error && <ErrorBox error={error} />}
      {loading && <Loading />}
      {data && <>
        <p className="mb-4 text-[13px] text-muted">
          行情截至 {data.date}；扣非、审计意见、公告{data.synced_at ? `同步于 ${data.synced_at}` : '尚未同步（运行 python -m backend.cli stinfo）'}。
          摘帽条件按交易所财务类规则简化判断，规范类、重大违法类情形只能从公告标题提示，需自行阅读公告。仅供筛选，不构成投资建议。
        </p>
        {watch.length > 0 && (
          <Card className="mb-4" title={`关注股新公告（近 30 天未读 ${alerts.length} 条）`} extra={
            <div className="flex items-center gap-2">
              <span className="text-[12px] text-faint">{checkMsg}</span>
              <Button variant="ghost" onClick={check} disabled={checking}>{checking ? '检查中…' : '检查新公告'}</Button>
              <Button variant="ghost" onClick={() => markRead(alerts.map(a => a.art_code))} disabled={!alerts.length}>全部已读</Button>
            </div>}>
            {alerts.length === 0 && <p className="text-[13px] text-faint">没有未读公告（只列风险警示、重整、立案、占用、业绩预告等几类）</p>}
            <ul className="max-h-[240px] space-y-1.5 overflow-auto text-[13px]">
              {alerts.map(n => (
                <li key={n.art_code} className="flex flex-wrap items-center gap-2">
                  <span className="num text-faint">{n.date}</span>
                  <button className="cursor-pointer font-medium hover:text-accent-text" onClick={() => setPicked(n.code)}>{n.name}</button>
                  {n.tags.map(t => <Badge key={t} tone={t === '立案处罚' || t === '终止上市风险' ? 'up' : 'neutral'}>{t}</Badge>)}
                  <a className="hover:text-accent-text hover:underline" target="_blank" rel="noreferrer" href={link(n.code, n.art_code)}
                    onClick={() => markRead([n.art_code])}>{n.title}</a>
                </li>
              ))}
            </ul>
          </Card>
        )}
        <div className="mb-4 grid grid-cols-3 gap-3">
          <Stat label="当前 ST 公司" value={all.length} sub={[4, 3, 2, 1].map(l => `${LEVELS[l].label} ${all.filter(r => r.level === l).length}`).join(' · ')} />
          <Stat label="摘帽条件全部通过" value={all.filter(r => passed(r) === r.checks.length).length} sub="仍需核对戴帽原因是否已消除" />
          <Stat label="已公告摘帽" value={all.filter(r => r.removal_date).length} sub="名称和行情尚未更新" />
        </div>

        {/* 上：筛选（每类条件一行）；下：结果，排序在结果表上方 */}
        <Card className="mb-4" title="筛选" extra={<button className="cursor-pointer text-[12px] text-muted hover:text-accent-text" onClick={() => setS(EMPTY)}>清空</button>}>
          <div className="space-y-2.5 text-[12px]">
            <Row label="模板">
              {PRESETS.map(p => <Chip key={p.name} on={false} title={p.desc} onClick={() => setS(p.s)}>{p.name}</Chip>)}
              {screens.length > 0 && <span className="mx-1 h-4 w-px bg-line" />}
              {screens.map(x => (
                <span key={x.name} className="inline-flex items-center rounded-full border border-accent/50 bg-accent-soft text-accent-text">
                  <button className="cursor-pointer py-1 pr-1 pl-2.5 hover:underline" title={describe(x.s).join(' ｜ ')} onClick={() => setS({ ...EMPTY, ...x.s })}>{x.name}</button>
                  <button className="cursor-pointer py-1 pr-2 pl-0.5 opacity-60 hover:opacity-100" title="删除" onClick={() => removeScreen(x.name)}>×</button>
                </span>
              ))}
              {saving ? (
                <span className="inline-flex items-center gap-1">
                  <input autoFocus className="field !h-7 w-[150px] text-[12px]" placeholder="起个名字，回车保存" value={saveName}
                    onChange={e => setSaveName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') saveScreen(); if (e.key === 'Escape') setSaving(false) }} />
                  <button className="cursor-pointer text-faint hover:text-text" onClick={() => setSaving(false)}>取消</button>
                </span>
              ) : <button className="cursor-pointer px-1 text-accent-text hover:underline" title="把当前筛选和排序存在本浏览器" onClick={() => setSaving(true)}>+ 保存当前</button>}
            </Row>
            <Row label="警示">
              {[4, 3, 2, 1].map(l => (
                <Chip key={l} on={s.levels.includes(l)} title={LEVELS[l].desc} onClick={() => set({ levels: toggle(s.levels, l) })}>
                  {LEVELS[l].label} {all.filter(r => r.level === l).length}
                </Chip>
              ))}
            </Row>
            <Row label="公告">
              {Object.entries(FLAGS).map(([k, f]) => (
                <Chip key={k} on={s.flags.includes(k)} onClick={() => set({ flags: toggle(s.flags, k) })}>{k === 'watch' ? `${f.label} ${watch.length}` : f.label}</Chip>
              ))}
            </Row>
            <Row label="行业">
              {s.sectors.map(x => <Chip key={x} on onClick={() => set({ sectors: s.sectors.filter(y => y !== x) })}>{x} ×</Chip>)}
              <select className="field !h-7 text-[12px]" value="" onChange={e => e.target.value && set({ sectors: toggle(s.sectors, e.target.value) })}>
                <option value="">{s.sectors.length ? '+ 行业' : '全部行业'}</option>
                {sectors.filter(([n]) => !s.sectors.includes(n)).map(([n, c]) => <option key={n} value={n}>{n}（{c}）</option>)}
              </select>
            </Row>
            <Row label="数值">
              {s.rules.map((r, i) => (
                <span key={i} className="inline-flex items-center gap-1 rounded-lg border border-line py-0.5 pr-1.5 pl-1">
                  <select className="h-6 cursor-pointer bg-transparent text-[12px] outline-none" value={r.field}
                    onChange={e => set({ rules: s.rules.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)) })}>
                    {Object.entries(NUMS).map(([k, n]) => <option key={k} value={k}>{n.label}（{n.unit}）</option>)}
                  </select>
                  <input className="field num !h-6 w-14 !px-1.5 text-[12px]" placeholder="最小" defaultValue={r.min ?? ''} key={`${i}-${r.field}-min-${r.min}`}
                    onBlur={e => set({ rules: s.rules.map((x, j) => (j === i ? { ...x, min: numOrNull(e.target.value) } : x)) })} />
                  <span className="text-faint">~</span>
                  <input className="field num !h-6 w-14 !px-1.5 text-[12px]" placeholder="最大" defaultValue={r.max ?? ''} key={`${i}-${r.field}-max-${r.max}`}
                    onBlur={e => set({ rules: s.rules.map((x, j) => (j === i ? { ...x, max: numOrNull(e.target.value) } : x)) })} />
                  <button className="cursor-pointer text-faint hover:text-up" title="删除" onClick={() => set({ rules: s.rules.filter((_, j) => j !== i) })}>×</button>
                </span>
              ))}
              <button className="cursor-pointer px-1 text-accent-text hover:underline" onClick={() => set({ rules: [...s.rules, { field: 'profit_streak', min: null, max: null }] })}>+ 条件</button>
            </Row>
          </div>
        </Card>

          <div className="min-w-0">
            <Card title={`公司 · ${total} 只${rows.length < total ? `，显示前 ${rows.length} 只` : ''}`}
              extra={<input className="field h-8 w-[180px] text-[13px]" placeholder="搜索代码 / 名称 / 行业" value={q} onChange={e => setQ(e.target.value)} />}>
              <div className="mb-3 flex flex-wrap items-center gap-1.5 text-[12px]">
                <span className="mr-1 text-muted" title="先按第 1 项排，相同的再按第 2 项。选指标时自动设成好的在前">排序</span>
                {s.order.map((o, i) => (
                  <span key={i} className="inline-flex items-center gap-1 rounded-lg border border-line py-0.5 pr-1.5 pl-2">
                    <span className="num text-faint">{i + 1}</span>
                    <select className="h-6 cursor-pointer bg-transparent text-[12px] outline-none" value={o.field}
                      onChange={e => set({ order: s.order.map((x, j) => (j === i ? { field: e.target.value, desc: goodDesc(e.target.value) } : x)) })}>
                      {Object.entries(NUMS).map(([k, n]) => <option key={k} value={k}>{n.label}</option>)}
                    </select>
                    <button className="cursor-pointer rounded px-1 text-accent-text hover:bg-surface-2" title="切换方向"
                      onClick={() => set({ order: s.order.map((x, j) => (j === i ? { ...x, desc: !x.desc } : x)) })}>{o.desc ? '高→低' : '低→高'}</button>
                    <button className="cursor-pointer text-faint hover:text-up" title="删除" onClick={() => set({ order: s.order.filter((_, j) => j !== i) })}>×</button>
                  </span>
                ))}
                {s.order.length < 4 && <button className="cursor-pointer px-1 text-accent-text hover:underline" onClick={() => set({ order: [...s.order, { field: 'ytd_np_yoy', desc: true }] })}>+ 排序</button>}
                <span className="ml-auto text-muted">显示</span>
                <Segmented value={String(s.limit ?? 'all')} onChange={v => set({ limit: v === 'all' ? null : +v })}
                  options={[{ value: 'all', label: '全部' }, { value: '10', label: '前10' }, { value: '20', label: '前20' }, { value: '50', label: '前50' }]} />
              </div>
              {rows.length ? <DataTable key={JSON.stringify(s)} cols={cols} rows={rows.map((r, i) => ({ ...r, _rank: i + 1 }))} maxHeight={720} frozen={2} onRowClick={r => setPicked(r.code)} />
                : <Empty text="没有公司满足全部条件，试着放宽或去掉一个条件" />}
              <p className="mt-3 text-[11px] leading-relaxed text-faint">
                点一行看摘帽条件、戴帽原因和公告，☆ 加关注后提醒新公告。摘帽条件 {all[0]?.checks.length ?? 4} 项均为财务类：年报盈利或营收达标、本年预估、净资产为正、审计意见。
                连续改善：单季归母净利润同比降幅不超过 5%（ROE 累计值降幅不超过 0.5 个百分点）记为改善或持平，从最新一期往回数。
              </p>
            </Card>
            {current && <Detail key={current.code} r={current} onClose={() => setPicked('')} />}
          </div>
      </>}
    </>
  )
}

function Detail({ r, onClose }: { r: Stock; onClose: () => void }) {
  const nav = useNavigate()
  const c = useColors()
  const ax = axisStyle(c)
  const option: EChartsOption = {
    legend: { left: 'center', right: 'auto' },
    grid: { left: 8, right: 8, top: 48, bottom: 4, containLabel: true },
    xAxis: { type: 'category', data: r.quarters.map(x => x.period), ...ax },
    yAxis: [{ type: 'value', name: '亿元', ...ax }, { type: 'value', name: 'ROE %', ...ax, splitLine: { show: false } }],
    series: [
      { name: '单季归母净利润', type: 'bar', barMaxWidth: 20, itemStyle: { color: c.series[0] },
        data: r.quarters.map(x => (x.single_profit == null ? null : +(x.single_profit / 1e8).toFixed(2))) },
      { name: '累计ROE', type: 'line', yAxisIndex: 1, itemStyle: { color: c.accent }, data: r.quarters.map(x => x.roe) },
    ],
  }
  return (
    <div ref={el => el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })} className="mt-4">
      <Card title={`${r.name} ${shortCode(r.code)} · ${LEVELS[r.level].label} · 摘帽条件通过 ${passed(r)}/${r.checks.length}`}
        extra={<div className="flex gap-2">
          <Button variant="ghost" onClick={() => nav(`/stock/${r.code}`)}>个股看板</Button>
          <Button variant="ghost" onClick={onClose}>关闭</Button>
        </div>}>
        <p className="mb-3 text-[13px] text-muted">
          {r.removal_date && <b className="text-warn">{r.removal_date} 已公告撤销风险警示，本页行情和名称尚未更新。</b>}
          警示依据（按数据推断）：{r.reasons.join('、')}
          {r.pledge != null && `　·　股权质押占总股本 ${fmt(r.pledge, 1)}%（全部股东合计）`}
          {r.restructure && `　·　重整阶段：${r.restructure}`}
        </p>
        <div className="mb-4 space-y-3">
          {([['reason', '戴帽原因'], ['occupy', '资金占用'], ['investor', '重整投资人']] as const).map(([k, label]) => {
            const x = r.texts[k]
            if (!x) return k === 'reason' ? <p key={k} className="text-[13px] text-faint">戴帽原因：近一年公告里没有提取到，请查公告</p> : null
            return (
              <div key={k} className="rounded-lg bg-surface-2 px-3 py-2.5 text-[13px]">
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <b>{label}</b><span className="text-[12px] text-faint">公告原文摘录 · {x.notice_date}</span>
                  <a className="text-[12px] text-accent-text hover:underline" target="_blank" rel="noreferrer" href={link(r.code, x.art_code)}>{x.title}</a>
                </div>
                <p className="leading-relaxed text-muted">{x.excerpt}</p>
              </div>
            )
          })}
        </div>
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
          <div>
            <h3 className="mb-2 text-[13px] font-semibold">摘帽条件清单</h3>
            <ul className="space-y-2 text-[13px]">
              {r.checks.map(x => (
                <li key={x.label} className="flex gap-2">
                  <Badge tone={x.ok ? 'down' : x.ok === false ? 'up' : 'neutral'}>{x.ok ? '通过' : x.ok === false ? '未过' : '无数据'}</Badge>
                  <div><div>{x.label}</div><div className="text-[12px] text-faint">{x.detail}</div></div>
                </li>
              ))}
            </ul>
            <h3 className="mt-4 mb-2 text-[13px] font-semibold">近一年处罚与占用<span className="ml-1 font-normal text-faint">（信息，不计入条件）</span></h3>
            {ONE_YEAR_TAGS.some(t => r.last_event?.[t]) ? (
              <ul className="space-y-1 text-[13px]">
                {lastEvents(r).map(x => (
                  <li key={x.tag}>{x.tag === '立案处罚' ? '立案处罚' : '资金占用/违规担保'}：最近一次为 <b>{x.kind}</b>，{x.date} 公告
                    {x.title && <span className="text-faint">（{x.title}）</span>}</li>
                ))}
              </ul>
            ) : <p className="text-[13px] text-faint">近一年没有这两类公告</p>}
          </div>
          <div>
            <h3 className="mb-2 text-[13px] font-semibold">近 {r.quarters.length} 个季度</h3>
            <Chart option={option} height={260} />
          </div>
        </div>
        <h3 className="mt-4 mb-2 text-[13px] font-semibold">相关公告（标题关键词匹配，最多 25 条）</h3>
        {r.notices.length === 0 && <p className="text-[13px] text-faint">近一年没有匹配的公告</p>}
        <ul className="space-y-1.5 text-[13px]">
          {r.notices.map(n => (
            <li key={n.art_code} className="flex flex-wrap items-center gap-2">
              <span className="num text-faint">{n.date}</span>
              {n.tags.map(t => <Badge key={t}>{t}</Badge>)}
              <a className="hover:text-accent-text hover:underline" target="_blank" rel="noreferrer"
                href={link(r.code, n.art_code)}>{n.title}</a>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}
