/** 当前市场：A 股、美股（标普500 + 纳斯达克100）或港股（中证港股通综合 + A+H 公司）。页面共用，切换后整页重载，避免不同市场的缓存数据混在一起。 */
export type Market = 'cn' | 'us' | 'hk'

const read = (): Market => {
  try { const m = localStorage.getItem('market'); return m === 'us' || m === 'hk' ? m : 'cn' } catch { return 'cn' }
}

export const market: Market = read()
export const isCn = market === 'cn'
export const isUs = market === 'us'
export const isHk = market === 'hk'
/** 取当前市场对应的文字或设置 */
export const byMarket = <T,>(v: Record<Market, T>): T => v[market]
/** 股票代码属于哪个市场 */
export const marketOf = (code: string): Market => (/^(sh|sz|bj)\./.test(code) ? 'cn' : code.startsWith('hk.') ? 'hk' : 'us')
/** 按市场区分的本地存储键 */
export const marketKey = (key: string) => (isCn ? key : `${key}:${market}`)

export function setMarket(m: Market, hash = '#/') {
  try { localStorage.setItem('market', m) } catch { /* ignore */ }
  window.location.hash = hash
  window.location.reload()
}
