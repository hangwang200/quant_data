/** 当前市场：A 股或美股（标普500 + 纳斯达克100）。页面共用，切换后整页重载，避免两个市场的缓存数据混在一起。 */
export type Market = 'cn' | 'us'

const read = (): Market => {
  try { return localStorage.getItem('market') === 'us' ? 'us' : 'cn' } catch { return 'cn' }
}

export const market: Market = read()
export const isUs = market === 'us'
/** 按市场区分的本地存储键 */
export const marketKey = (key: string) => (isUs ? `${key}:us` : key)

export function setMarket(m: Market, hash = '#/') {
  try { localStorage.setItem('market', m) } catch { /* ignore */ }
  window.location.hash = hash
  window.location.reload()
}
