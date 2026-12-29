import { Card, ErrorBox, Loading, Segmented } from './ui'
import { TimeRange, windowBounds, type Win } from './TimeRange'
import { Chart, axisStyle } from './Chart'
import { useFetch, useStored } from '../lib/hooks'
import { byMarket, isCn, isHk, isUs } from '../lib/market'
import { useColors } from '../lib/theme'
import { money } from '../lib/format'
import type { Row } from '../lib/api'

type Kind = 'all' | '12' | '03' | '06' | '09'
const KINDS: { value: Kind; label: string }[] = [
  { value: 'all', label: '全部' }, { value: '12', label: '年报' }, { value: '03', label: '一季报' },
  { value: '06', label: '半年报' }, { value: '09', label: '三季报' },
]

/** 营收与利润、费用结构：共用一组时间段和报告类型筛选 */
export function FinCharts({ code }: { code: string }) {
  const c = useColors()
  const [win, setWin] = useStored<Win>('stock_fin_win', { preset: '5Y' })
  const [kind, setKind] = useStored<Kind>('stock_fin_kind', 'all')
  const res = useFetch<Row[]>(`/api/stocks/${code}/financials?limit=100`)
  const controls = (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-muted">
      <div className="flex flex-wrap items-center gap-2">报告期<TimeRange value={win} onChange={setWin} presets={['1Y', '3Y', '5Y', '10Y', 'ALL']} /></div>
      <Segmented value={kind} onChange={setKind} options={KINDS} />
    </div>
  )
  const body = () => {
    if (res.error) return <ErrorBox error={res.error} />
    if (!res.data) return <Loading />
    const all = res.data
    if (!all.length) return <div className="py-10 text-center text-faint">暂无财报数据</div>
    // 以最新报告期为终点；预设窗口不含起点当天，"3年"正好是 12 个季度 / 3 份年报
    const [a, b] = windowBounds(win, String(all[all.length - 1].report_date))
    const data = all.filter(r => {
      const d = String(r.report_date)
      return (win.preset === 'CUSTOM' ? d >= a : d > a) && d <= b && (kind === 'all' || d.slice(5, 7) === kind)
    })
    if (!data.length) return <div className="py-10 text-center text-faint">所选时间段内没有这类报告</div>
    const x = data.map(r => r.report_date)
    const yi = (v: number | null) => (v == null ? null : +(v / 1e8).toFixed(2))
    const latest = data[data.length - 1]
    const unit = byMarket({ cn: '亿元', hk: '亿港元', us: '亿美元' })
    return (
      <div className="grid gap-6 xl:grid-cols-2">
        <div>
          <div className="mb-1 flex flex-wrap items-center justify-between gap-x-3">
            <h3 className="text-[13px] font-semibold">营收与利润（{unit}，年初至报告期末累计）</h3>
            <span className="text-[12px] text-faint">{latest.report_date}：营收 {money(latest.revenue)} · 净利 {money(latest.net_profit)}</span>
          </div>
          <Chart height={280} option={{
            xAxis: { type: 'category', data: x, ...axisStyle(c), splitLine: { show: false } },
            yAxis: [{ type: 'value', ...axisStyle(c) }, { type: 'value', ...axisStyle(c), splitLine: { show: false }, axisLabel: { formatter: '{value}%', color: c.faint, fontSize: 11 } }],
            series: [
              { name: '营业总收入', type: 'bar', data: data.map(r => yi(r.revenue)), barMaxWidth: 14, itemStyle: { borderRadius: [3, 3, 0, 0] } },
              { name: '净利润', type: 'bar', data: data.map(r => yi(r.net_profit)), barMaxWidth: 14, itemStyle: { borderRadius: [3, 3, 0, 0] } },
              { name: '营收同比', type: 'line', yAxisIndex: 1, data: data.map(r => (r.revenue_yoy == null ? null : +r.revenue_yoy.toFixed(2))), symbolSize: 4, lineStyle: { width: 1.4 } },
            ],
          }} />
        </div>
        <div>
          <h3 className="mb-1 text-[13px] font-semibold">费用结构（{unit}，年初至报告期末累计）</h3>
          {!data.some(r => [r.op_cost, r.sell_exp, r.admin_exp, r.rd_exp, r.fin_exp].some(v => v != null))
            ? <div className="py-24 text-center text-faint">{isHk ? '港股数据源没有费用明细' : '没有这些费用科目的数据（银行、保险等公司的利润表结构不同）'}</div> : (
          <Chart height={280} option={{
            xAxis: { type: 'category', data: x, ...axisStyle(c), splitLine: { show: false } },
            yAxis: { type: 'value', ...axisStyle(c) },
            series: [
              { name: '营业支出', type: 'bar', stack: 'e', data: data.map(r => yi(r.op_cost)), barMaxWidth: 18 },
              { name: '销售费用', type: 'bar', stack: 'e', data: data.map(r => yi(r.sell_exp)) },
              { name: !isCn ? '其他营业费用' : '管理费用', type: 'bar', stack: 'e', data: data.map(r => yi(r.admin_exp)) },
              ...(isUs ? [{ name: '研发费用', type: 'bar' as const, stack: 'e', data: data.map(r => yi(r.rd_exp)) }] : []),
              { name: '财务费用', type: 'bar', stack: 'e', data: data.map(r => yi(r.fin_exp)) },
            ],
          }} />
          )}
        </div>
      </div>
    )
  }
  return <Card className="mt-4" title="营收与利润 · 费用结构"><div className="mb-4">{controls}</div>{body()}</Card>
}
