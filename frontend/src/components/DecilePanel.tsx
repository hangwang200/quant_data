import { byMarket } from '../lib/market'
import { useMemo, useState } from 'react'
import type { EChartsOption } from 'echarts'
import { Button, Card, ErrorBox, Loading, Segmented } from './ui'
import { Chart, axisStyle } from './Chart'
import { useFetch } from '../lib/hooks'
import { useColors } from '../lib/theme'

interface Group { label: string; ann_return: number }
interface Indicator {
  key: string; label: string; formula: string; available: boolean; missing: string[]
  groups: Group[] | null; n_periods?: number; avg_stocks?: number; start?: string; end?: string
  mode?: 'single'; period?: string; buy?: string; sell?: string; n?: number
}

const LABELS = Array.from({ length: 10 }, (_, g) => `${g * 10}-${(g + 1) * 10}%`)

/** 大 → 小 箭头条，模仿参考图底部的方向指示，下方写明两端含义 */
function Arrow({ label, neutral }: { label: string; neutral: boolean }) {
  const scope = neutral ? '行业内' : ''
  return (
    <>
    <div className="mt-1 flex items-center gap-2 text-[12px]">
      <span className="font-semibold text-accent-text">大</span>
      <div className="relative h-6 flex-1 overflow-hidden rounded-r-full"
        style={{ background: 'linear-gradient(90deg, var(--accent) 0%, var(--accent-soft) 100%)', clipPath: 'polygon(14px 0, 100% 0, 100% 100%, 14px 100%, 0 50%)' }}>
        <span className="absolute inset-0 flex items-center justify-center text-[12px] font-semibold text-white mix-blend-normal"
          style={{ textShadow: '0 1px 2px rgba(0,0,0,.35)' }}>{label}</span>
      </div>
      <span className="text-faint">小</span>
    </div>
    <div className="mt-1 flex justify-between gap-3 text-[11px] text-faint">
      <span>大：0-10% 组，{scope}指标值最高</span>
      <span className="text-right">小：90-100% 组，{scope}指标值最低</span>
    </div>
    </>
  )
}

function DecileChart({ ind, neutral }: { ind: Indicator; neutral: boolean }) {
  const c = useColors()
  const ax = axisStyle(c)
  const ok = ind.available && ind.groups
  const option = useMemo<EChartsOption>(() => ({
    grid: { left: 8, right: 8, top: 40, bottom: 4, containLabel: true },
    legend: { show: false },
    tooltip: { trigger: 'axis', valueFormatter: v => (v == null ? '—' : `${Number(v).toFixed(2)}%`) },
    xAxis: { type: 'category', data: LABELS, ...ax, axisLabel: { ...ax.axisLabel, fontSize: 10, interval: 0 } },
    yAxis: {
      type: 'value', ...ax, name: ind.mode === 'single' ? '区间收益（%）' : '年化收益（%）',
      nameGap: 18, nameTextStyle: { color: c.text, fontSize: 11, align: 'left' },
      // 上下留白，避免柱顶数值标签压到坐标轴名称
      boundaryGap: ['8%', '8%'],
    },
    series: [{
      type: 'bar', barWidth: '62%', name: ind.mode === 'single' ? '区间收益' : '年化收益',
      // 缺数据：用等高的虚线空柱占位
      data: ok ? ind.groups!.map(g => g.ann_return) : LABELS.map(() => 1),
      itemStyle: ok
        ? { color: c.accent, borderRadius: [4, 4, 0, 0] }
        : { color: 'transparent', borderColor: c.line, borderType: 'dashed', borderWidth: 1, borderRadius: [4, 4, 0, 0] },
      label: ok ? { show: true, position: 'top', color: c.text, fontSize: 11, fontWeight: 600, formatter: p => Number(p.value).toFixed(2) } : { show: false },
      emphasis: { disabled: !ok },
      silent: !ok,
    }],
  }), [ind, c, ok, ax])

  return (
    <Card title={ind.label} extra={ok ? <span className="text-[11px] text-faint">{ind.mode === 'single' ? `${ind.buy} ~ ${ind.sell} · ${ind.n} 只` : `${ind.start} ~ ${ind.end} · ${ind.n_periods} 期 · 均 ${ind.avg_stocks} 只`}</span> : undefined}>
      <div className="mb-2 text-[12px] text-muted">= {ind.formula}</div>
      <div className="relative">
        <Chart option={option} height={230} />
        {!ok && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1 text-center">
            <span className="rounded-full border border-line bg-surface px-3 py-1 text-[12px] font-medium text-muted">数据缺失</span>
            <span className="max-w-[80%] text-[11px] leading-relaxed text-faint">缺少：{ind.missing.join('；')}</span>
          </div>
        )}
      </div>
      <Arrow label={ind.label} neutral={neutral} />
    </Card>
  )
}

export function DecilePanel() {
  const [date, setDate] = useState('')
  const [sector, setSector] = useState('')
  const [mode, setMode] = useState<'all' | 'neutral'>('all')
  const neutral = mode === 'neutral'
  const { data: sectors } = useFetch<string[]>('/api/financials/sectors')
  const qs = new URLSearchParams({ ...(date && { date }), ...(sector && { sector }), ...(neutral && { neutral: 'true' }) }).toString()
  const { data, error, loading } = useFetch<Indicator[]>(`/api/financials/deciles${qs ? `?${qs}` : ''}`)
  const single = loading ? undefined : data?.find(x => x.period)
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <input className="field num" type="date" value={date} onChange={e => setDate(e.target.value)} title="任选日期，自动吸附到最近的报告期" />
        {date && <Button onClick={() => setDate('')}>恢复全区间</Button>}
        <select className="field" value={sector} onChange={e => setSector(e.target.value)} title="行业大类">
          <option value="">全部行业</option>
          {sectors?.map(s => <option key={s} value={s}>{s}</option>)}
        </select>
        <Segmented value={mode} onChange={setMode} options={[{ value: 'all', label: '统一排序' }, { value: 'neutral', label: '行业内分组' }]} />
        <span className="text-[13px] text-muted">
          {date
            ? (single ? `选择日期 ${date} → 最近报告期 ${single.period}` : '定位报告期…')
            : '未选日期：2015 年至今全区间'}
        </span>
      </div>
      <p className="mb-4 text-[13px] text-muted">
        {date
          ? `按该报告期的指标从大到小分 10 组；在该期法定披露截止日后第一个交易日开盘等权买入，持有到下一报告期披露截止日（或最新交易日）收盘，柱高为各组区间收益（%，不计成本，${byMarket({ cn: '全 A 股，剔除 ST', hk: '全部港股', us: '标普500、纳斯达克100 成分股' })}）。`
          : `月末按指标从大到小排序分 10 组（只用已公告财报），下月首个交易日开盘等权买入、月末收盘卖出，柱高为各组年化收益（%，不计成本，${byMarket({ cn: '全 A 股，剔除 ST', hk: '全部港股', us: '标普500、纳斯达克100 成分股' })}）。`}
        库内缺少所需字段的指标以空白占位。
        {sector && ` 当前样本仅限「${sector}」行业大类。`}
        {neutral && ' 行业内分组：在每个证监会细分行业内按指标排名分组（少于 10 只的行业不参与），以剔除行业间基本面差异。'}
        {(sector || neutral) && ' 行业按当前分类划分，并非历史时点分类。'}
      </p>
      {error && <ErrorBox error={error} />}
      {loading ? <Loading text="计算分层收益…" /> : !error && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {data?.map(ind => <DecileChart key={ind.key} ind={ind} neutral={neutral} />)}
        </div>
      )}
    </>
  )
}
