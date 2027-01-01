import { useState } from 'react'
import { byMarket, isUs } from '../lib/market'

export interface Example { title: string; expr: string; desc: string; better?: 'high' | 'low' }

/** 过滤公式：结果为 1/0，用在选股器和回测的"过滤公式" */
export const FILTER_EXAMPLES: Example[] = [
  { title: '只要股息率前 10 只', expr: 'top(dividend_yield, 10)', desc: 'top(因子, 几只)：取数值最大的' },
  { title: '只要 PE 最低的 5 只', expr: 'bottom(where(pe_ttm > 0, pe_ttm, 1 / 0), 5)', desc: 'bottom 取数值最小的' },
  ...(isUs ? [] : [{ title: byMarket({ cn: 'A 股相对最便宜的 10 只 A+H', hk: 'H 股相对最便宜的 10 只 A+H', us: '' }), expr: byMarket({ cn: 'bottom(ah_premium, 10)', hk: 'top(ah_premium, 10)', us: '' }), desc: byMarket({ cn: 'AH 溢价率越低，A 股越便宜', hk: 'AH 溢价率越高，H 股越便宜', us: '' }) }]),
  { title: '综合得分前 10 只', expr: 'top(rank(ep) + rank(roe_ann), 10)', desc: 'top 里可以直接写组合公式' },
  { title: 'ROE 前 100 且 PE 最低 100', expr: 'top(roe_ann, 100) and bottom(where(pe_ttm > 0, pe_ttm, 1 / 0), 100)', desc: '两个名单取交集' },
  { title: '只要前 10%（按比例）', expr: 'rank(dividend_yield) > 0.9', desc: 'rank 是 0–1 的排名，0.9 以上即前 10%' },
  ...(byMarket({ cn: true, hk: false, us: false }) ? [
    { title: '行业内人均净利润前 10%', expr: 'ind_rank(net_profit_pc) > 0.9', desc: '只和同行比，不会全选到银行、能源' },
  ] : []),
]

/** 打分公式：每只股票一个分数，用于因子分析、回测打分 */
export const SCORE_EXAMPLES: Example[] = [
  { title: '两个因子排名相加', expr: 'rank(ep) + rank(roe_ann)', desc: '便宜 + 赚钱能力强', better: 'high' },
  { title: '不同权重', expr: 'zscore(ep) + 0.5 * zscore(roe_ann) - 0.5 * zscore(vol_60)', desc: '减号表示这个因子越小越好', better: 'high' },
  { title: '先选 ROE 前 300，再按 EP 排', expr: 'where(top(roe_ann, 300), ep, 1 / 0)', desc: '1 / 0 表示剔除，不在前 300 的不参与', better: 'high' },
  { title: '只看市值前 500 的公司', expr: 'where(top(float_mv, 500), rank(ep) + rank(roe_ann), 1 / 0)', desc: '大公司里挑便宜又赚钱的', better: 'high' },
  { title: '行业内比较', expr: 'ind_rank(ep) + ind_rank(roe_ann)', desc: '只和同行比，不会全选到银行股', better: 'high' },
]

export function FormulaExamples({ items, onPick, open = false, note }: { items: Example[]; onPick: (e: Example) => void; open?: boolean; note?: string }) {
  const [show, setShow] = useState(open)
  return (
    <div className="text-[12px]">
      <button type="button" aria-expanded={show} className="cursor-pointer text-accent-text hover:underline" onClick={() => setShow(s => !s)}>{show ? '收起例子' : '看例子（点击填入）'}</button>
      {show && (
        <>
          {note && <p className="mt-1.5 leading-relaxed text-muted">{note}</p>}
          <div className="mt-1.5 grid gap-1.5 [grid-template-columns:repeat(auto-fill,minmax(250px,1fr))]">
            {items.map(e => (
              <button key={e.title} type="button" title={e.expr} onClick={() => onPick(e)}
                className="cursor-pointer rounded-lg border border-line px-2.5 py-1.5 text-left transition hover:border-accent hover:bg-accent-soft">
                <div className="text-[12.5px] font-medium">{e.title}</div>
                <code className="block font-mono text-[11px] break-all text-muted">{e.expr}</code>
                <div className="text-[11px] text-faint">{e.desc}</div>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
