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
  roe: number | null; bps: number | null; profit_streak: number; roe_streak: number; st_since: string | null; st_years: number
  prob: number; level: number; removal_date: string | null; reasons: string[]; checks: Check[]; tags: string[]; notices: Notice[]; quarters: Quarter[]
}
interface Calib { bin: string; n: number; removed: number; delisted: number; ret_median: number; ret_mean: number; loss_half: number }
interface Data { date: string; rows: Stock[]; calibration: Calib[]; n_history: number; base_rate: number; synced_at: string | null }

const LEVELS: Record<number, { label: string; tone: 'up' | 'warn' | 'accent' | 'neutral'; desc: string }> = {
  4: { label: '退市高危', tone: 'up', desc: '股价<1.5、流通市值<6亿、净资产为负或审计无法表示/否定' },
  3: { label: '*ST', tone: 'warn', desc: '退市风险警示' },
  2: { label: 'ST·有问题', tone: 'accent', desc: '亏损、审计非标、立案或资金占用' },
  1: { label: 'ST', tone: 'neutral', desc: '其他风险警示，未见上述问题' },
}
const WATCH_KEY = 'st-watch'
const READ_KEY = 'st-watch-read'        // 已读公告
const CHECKED_KEY = 'st-watch-checked'  // 上次自动检查时间
const readList = (key: string): string[] => {
  try { return JSON.parse(localStorage.getItem(key) ?? '[]') } catch { return [] }
}
const save = (key: string, value: unknown) => {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* ignore */ }
}
const link = (code: string, art: string) => `https://data.eastmoney.com/notices/detail/${code.slice(3)}/${art}.html`
const passed = (r: Stock) => r.checks.filter(c => c.ok).length
const failed = (r: Stock) => r.checks.filter(c => c.ok === false).length
/** 摘帽候选：概率过半、非高危、净资产为正、本年累计盈利、无立案和终止上市公告 */
const isCandidate = (r: Stock) =>
  !r.removal_date && r.prob >= 50 && r.level < 4 && (r.bps ?? 0) > 0 && (r.ytd_np ?? 0) > 0 && !r.tags.includes('立案处罚') && !r.tags.includes('终止上市风险')

export default function StBoard() {
  const { data, error, loading, reload } = useFetch<Data>('/api/st/board')
  const [sector, setSector] = useState('')
  const [level, setLevel] = useState(0)
  const [minProb, setMinProb] = useState(0)
  const [minStreak, setMinStreak] = useState(0)
  const [trend, setTrend] = useState<'profit' | 'roe'>('profit')
  const [flags, setFlags] = useState({ candidate: false, restructure: false, noProbe: false, watch: false })
  const [q, setQ] = useState('')
  const [picked, setPicked] = useState('')
  const [watch, setWatch] = useState(() => readList(WATCH_KEY))
  const [read, setRead] = useState(() => readList(READ_KEY))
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
    const next = watch.includes(code) ? watch.filter(c => c !== code) : [...watch, code]
    setWatch(next)
    save(WATCH_KEY, next)
  }

  const all = data?.rows ?? []
  const rows = useMemo(() => (data?.rows ?? []).filter(r =>
    (!sector || r.sector === sector) && (!level || r.level === level) && r.prob >= minProb
    && (trend === 'profit' ? r.profit_streak : r.roe_streak) >= minStreak
    && (!flags.candidate || isCandidate(r)) && (!flags.restructure || r.tags.includes('重整'))
    && (!flags.noProbe || !r.tags.includes('立案处罚')) && (!flags.watch || watch.includes(r.code))
    && (!q || r.code.includes(q) || r.name.includes(q) || r.industry?.includes(q))),
  [data, sector, level, minProb, minStreak, trend, flags, watch, q])

  const sectors = useMemo(() => {
    const by = new Map<string, Stock[]>()
    for (const r of data?.rows ?? []) by.set(r.sector, [...(by.get(r.sector) ?? []), r])
    return [...by].map(([name, x]) => ({
      name, n: x.length, high: x.filter(r => r.level === 4).length, candidates: x.filter(isCandidate).length,
      prob: x.map(r => r.prob).sort((a, b) => a - b)[Math.floor(x.length / 2)],
    })).sort((a, b) => b.n - a.n)
  }, [data])

  const cols: Col[] = [
    { key: 'code', label: '关注', width: 44, sortable: false, render: r => (
      <button onClick={e => { e.stopPropagation(); toggleWatch(r.code) }} aria-label="关注" aria-pressed={watch.includes(r.code)}
        className={cx('cursor-pointer text-[15px]', watch.includes(r.code) ? 'text-warn' : 'text-faint')}>
        {watch.includes(r.code) ? '★' : '☆'}
      </button>) },
    { key: 'name', label: '股票', render: r => <div><div className="font-medium">{r.name}</div><div className="text-[11px] text-faint">{shortCode(r.code)}</div></div> },
    { key: 'industry', label: '行业', render: r => <div><div>{r.sector}</div><div className="text-[11px] text-faint">{r.industry ?? '—'}</div></div> },
    { key: 'level', label: '警示程度', render: r => <span title={r.reasons.join('、')} className="flex gap-1">
      <Badge tone={LEVELS[r.level].tone}>{LEVELS[r.level].label}</Badge>
      {r.removal_date && <Badge tone="down">已公告摘帽</Badge>}</span> },
    { key: 'prob', label: '摘帽概率', align: 'right', render: r => <span className="font-semibold">{fmt(r.prob, 0)}%</span> },
    { key: 'failed', label: '条件通过', align: 'right', sortable: false, render: r => <span className={cx(failed(r as Stock) > 0 && 'text-warn')}>{passed(r as Stock)}/{r.checks.length}</span> },
    { key: 'profit_streak', label: '利润连续(季)', align: 'right' },
    { key: 'roe_streak', label: 'ROE连续(季)', align: 'right' },
    { key: 'ytd_np', label: '累计归母(亿)', align: 'right', render: r => <span className={r.ytd_np < 0 ? 'text-down' : ''}>{r.ytd_np == null ? '—' : fmt(r.ytd_np / 1e8, 2)}</span> },
    { key: 'ytd_np_yoy', label: '利润同比', align: 'right', render: r => <span className={trendClass(r.ytd_np_yoy)}>{pct(r.ytd_np_yoy, 0, true)}</span> },
    { key: 'roe', label: '累计ROE', align: 'right', render: r => pct(r.roe, 1) },
    { key: 'pledge', label: '质押比例', align: 'right', render: r => <span className={cx(r.pledge >= 30 && 'text-warn')}>{pct(r.pledge, 1)}</span> },
    { key: 'restructure', label: '重整阶段', render: r => r.restructure ?? <span className="text-faint">—</span> },
    { key: 'st_types', label: '公告写明的原因', sortable: false, render: r => (r.st_types.length ? r.st_types.join('、') : <span className="text-faint">{r.texts.reason ? '已摘录，未归类' : '暂无摘录'}</span>) },
    { key: 'close', label: '股价', align: 'right', render: r => fmt(r.close, 2) },
    { key: 'float_mv', label: '流通市值(亿)', align: 'right', render: r => fmt(r.float_mv, 1) },
    { key: 'pb', label: 'PB', align: 'right', render: r => fmt(r.pb, 2) },
    { key: 'st_since', label: '戴帽日期', render: r => <span className="text-faint">{r.st_since ?? '—'}</span> },
    { key: 'tags', label: '近一年公告', sortable: false, render: r => (
      <span className="flex gap-1">{(r.tags as string[]).filter(t => t !== '业绩预告' && t !== '风险警示').map(t => (
        <Badge key={t} tone={t === '重整' || t === '摘帽进展' ? 'accent' : 'warn'}>{t}</Badge>))}</span>) },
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
  const chip = (key: keyof typeof flags, label: string) => (
    <button onClick={() => setFlags(f => ({ ...f, [key]: !f[key] }))} aria-pressed={flags[key]}
      className={cx('h-8 cursor-pointer rounded-lg border px-3 text-[12px] font-medium',
        flags[key] ? 'border-accent bg-accent-soft text-accent-text' : 'border-line text-muted hover:bg-surface-2')}>{label}</button>
  )

  return (
    <>
      <PageHeader eyebrow="Special Treatment" title="ST 看板" desc="按行业筛选 ST 公司：警示程度、摘帽条件、连续改善和历史摘帽概率" />
      {error && <ErrorBox error={error} />}
      {loading && <Loading text="首次打开要训练历史样本，约几秒…" />}
      {data && <>
        <p className="mb-4 text-[13px] text-muted">
          行情截至 {data.date}；扣非、审计意见、公告{data.synced_at ? `同步于 ${data.synced_at}` : '尚未同步（运行 python -m backend.cli stinfo）'}。
          摘帽概率由 {data.n_history} 条历史样本（2015 年起每年 11 月的 ST 股，看一年后是否摘帽）估计，只用财务、股价、市值和戴帽年限，
          不含立案、重整等公告信息。2024 年退市新规后规则已变，历史规律未必延续。仅供筛选，不构成投资建议。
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
        <div className="mb-4 grid grid-cols-2 gap-3 xl:grid-cols-4">
          <Stat label="当前 ST 公司" value={all.length} sub={[4, 3, 2, 1].map(l => `${LEVELS[l].label} ${all.filter(r => r.level === l).length}`).join(' · ')} />
          <Stat label="摘帽候选" value={all.filter(isCandidate).length} sub="概率≥50%、非高危、净资产正、累计盈利、无立案" />
          <Stat label="条件全部通过" value={all.filter(r => passed(r) === r.checks.length).length} sub="仍需核对戴帽原因是否已消除" />
          <Stat label="历史一年摘帽率" value={`${fmt(data.base_rate, 0)}%`} sub="全部历史样本的平均水平" />
        </div>

        <div className="mb-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
          <Card title="分行业（点击筛选）" pad={false}>
            <DataTable rowKey="name" maxHeight={300} rows={sectors} onRowClick={r => setSector(s => (s === r.name ? '' : r.name))}
              initialSort={{ key: 'n', desc: true }} cols={[
                { key: 'name', label: '行业大类', render: r => <span className={cx(sector === r.name && 'font-semibold text-accent-text')}>{r.name}</span> },
                { key: 'n', label: 'ST 家数', align: 'right' },
                { key: 'high', label: '退市高危', align: 'right' },
                { key: 'candidates', label: '摘帽候选', align: 'right' },
                { key: 'prob', label: '概率中位数', align: 'right', render: r => `${fmt(r.prob, 0)}%` },
              ]} />
          </Card>
          <Card title="概率靠不靠得住：历史检验" pad={false}>
            <DataTable rowKey="bin" maxHeight={300} rows={data.calibration} cols={[
              { key: 'bin', label: '预测概率', sortable: false },
              { key: 'n', label: '样本', align: 'right', sortable: false },
              { key: 'removed', label: '实际摘帽', align: 'right', sortable: false, render: r => pct(r.removed, 0) },
              { key: 'delisted', label: '退市', align: 'right', sortable: false, render: r => pct(r.delisted, 0) },
              { key: 'ret_median', label: '一年收益中位', align: 'right', sortable: false, render: r => pct(r.ret_median, 0, true) },
              { key: 'ret_mean', label: '收益平均', align: 'right', sortable: false, render: r => pct(r.ret_mean, 0, true) },
              { key: 'loss_half', label: '腰斩比例', align: 'right', sortable: false, render: r => pct(r.loss_half, 0) },
            ]} />
            <p className="px-5 py-3 text-[12px] leading-relaxed text-muted">
              每年只用更早年份训练。概率高的组摘帽更多、退市和腰斩更少，但<b>收益中位数并不更高</b>：摘帽预期往往已反映在股价里。
              它适合用来避开风险，不能当作收益预测。收益未扣成本，平均值受少数大涨股拉高。
            </p>
          </Card>
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-2">
          <select className="field" value={sector} onChange={e => setSector(e.target.value)} title="行业大类">
            <option value="">全部行业</option>
            {sectors.map(s => <option key={s.name} value={s.name}>{s.name}（{s.n}）</option>)}
          </select>
          <select className="field" value={level} onChange={e => setLevel(+e.target.value)} title="警示程度">
            <option value={0}>全部警示程度</option>
            {[1, 2, 3, 4].map(l => <option key={l} value={l}>{LEVELS[l].label}：{LEVELS[l].desc}</option>)}
          </select>
          <select className="field" value={minProb} onChange={e => setMinProb(+e.target.value)} title="最低摘帽概率">
            {[0, 30, 50, 70].map(p => <option key={p} value={p}>{p ? `概率 ≥ ${p}%` : '不限概率'}</option>)}
          </select>
          <Segmented value={trend} onChange={setTrend} options={[{ value: 'profit', label: '利润' }, { value: 'roe', label: 'ROE' }]} />
          <select className="field" value={minStreak} onChange={e => setMinStreak(+e.target.value)} title="连续上涨或持平的季数">
            {[0, 2, 3, 4, 6].map(n => <option key={n} value={n}>{n ? `连续 ≥ ${n} 季上涨/持平` : '不限连续季数'}</option>)}
          </select>
          {chip('candidate', '只看摘帽候选')}{chip('noProbe', '排除立案处罚')}{chip('restructure', '重整题材')}{chip('watch', `我的关注（${watch.length}）`)}
          <input className="field" placeholder="代码 / 名称 / 行业" value={q} onChange={e => setQ(e.target.value)} />
        </div>
        <p className="mb-3 text-[12px] text-faint">
          连续季数：单季归母净利润同比降幅不超过 5%（ROE：累计值同比降幅不超过 0.5 个百分点）记为上涨或持平，从最新一期往回数。点击行查看详情。
        </p>
        <Card title={`公司列表（${rows.length}）`} pad={false}>
          {rows.length ? <DataTable cols={cols} rows={rows} initialSort={{ key: 'prob', desc: true }} onRowClick={r => setPicked(r.code)} />
            : <Empty text="没有符合条件的公司" />}
        </Card>
        {current && <Detail key={current.code} r={current} onClose={() => setPicked('')} />}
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
      <Card title={`${r.name} ${shortCode(r.code)} · ${LEVELS[r.level].label} · 摘帽概率 ${fmt(r.prob, 0)}%`}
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
