export const regions = ['北美洲', '南美洲', '歐洲', '亞洲', '大洋洲', '非洲', '其他／未分類'] as const

export type Region = (typeof regions)[number]

const countries: Array<[string, Region, string[]]> = [
  ['美國', '北美洲', ['美國', 'United States', 'USA', 'U.S.A.', 'US']],
  ['加拿大', '北美洲', ['加拿大', 'Canada']],
  ['墨西哥', '北美洲', ['墨西哥', 'Mexico']],
  ['巴西', '南美洲', ['巴西', 'Brazil']],
  ['阿根廷', '南美洲', ['阿根廷', 'Argentina']],
  ['智利', '南美洲', ['智利', 'Chile']],
  ['哥倫比亞', '南美洲', ['哥倫比亞', 'Colombia']],
  ['秘魯', '南美洲', ['秘魯', 'Peru']],
  ['烏拉圭', '南美洲', ['烏拉圭', 'Uruguay']],
  ['英國', '歐洲', ['英國', 'United Kingdom', 'Britain', 'England', 'UK']],
  ['法國', '歐洲', ['法國', 'France']],
  ['德國', '歐洲', ['德國', 'Germany']],
  ['義大利', '歐洲', ['義大利', '意大利', 'Italy']],
  ['西班牙', '歐洲', ['西班牙', 'Spain']],
  ['荷蘭', '歐洲', ['荷蘭', 'Netherlands']],
  ['比利時', '歐洲', ['比利時', 'Belgium']],
  ['瑞士', '歐洲', ['瑞士', 'Switzerland']],
  ['奧地利', '歐洲', ['奧地利', 'Austria']],
  ['瑞典', '歐洲', ['瑞典', 'Sweden']],
  ['挪威', '歐洲', ['挪威', 'Norway']],
  ['丹麥', '歐洲', ['丹麥', 'Denmark']],
  ['芬蘭', '歐洲', ['芬蘭', 'Finland']],
  ['波蘭', '歐洲', ['波蘭', 'Poland']],
  ['捷克', '歐洲', ['捷克', 'Czech']],
  ['匈牙利', '歐洲', ['匈牙利', 'Hungary']],
  ['葡萄牙', '歐洲', ['葡萄牙', 'Portugal']],
  ['愛爾蘭', '歐洲', ['愛爾蘭', 'Ireland']],
  ['土耳其', '歐洲', ['土耳其', 'Turkey', 'Türkiye']],
  ['希臘', '歐洲', ['希臘', 'Greece']],
  ['日本', '亞洲', ['日本', 'Japan']],
  ['韓國', '亞洲', ['韓國', '南韓', 'South Korea', 'Korea']],
  ['中國', '亞洲', ['中國', 'China']],
  ['香港', '亞洲', ['香港', 'Hong Kong']],
  ['新加坡', '亞洲', ['新加坡', 'Singapore']],
  ['馬來西亞', '亞洲', ['馬來西亞', 'Malaysia']],
  ['泰國', '亞洲', ['泰國', 'Thailand']],
  ['越南', '亞洲', ['越南', 'Vietnam']],
  ['印尼', '亞洲', ['印尼', '印度尼西亞', 'Indonesia']],
  ['印度', '亞洲', ['印度', 'India']],
  ['菲律賓', '亞洲', ['菲律賓', 'Philippines']],
  ['以色列', '亞洲', ['以色列', 'Israel']],
  ['阿聯酋', '亞洲', ['阿聯酋', 'United Arab Emirates', 'UAE']],
  ['澳洲', '大洋洲', ['澳洲', '澳大利亞', 'Australia', 'Austrilia']],
  ['紐西蘭', '大洋洲', ['紐西蘭', '新西蘭', 'New Zealand']],
  ['南非', '非洲', ['南非', 'South Africa']],
  ['埃及', '非洲', ['埃及', 'Egypt']],
  ['摩洛哥', '非洲', ['摩洛哥', 'Morocco']],
]

function matchesAlias(value: string, alias: string): boolean {
  if (/^[\x00-\x7F]+$/.test(alias)) {
    const escaped = alias.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    return new RegExp(`(^|[^a-z])${escaped}($|[^a-z])`, 'i').test(value)
  }
  return value.includes(alias)
}

export function countryGroup(raw: string): { country: string; region: Region } {
  const value = raw.trim()
  if (!value) return { country: '未標明國家', region: '其他／未分類' }
  for (const [country, region, aliases] of countries) {
    if (aliases.some((alias) => matchesAlias(value, alias))) return { country, region }
  }
  return { country: value, region: '其他／未分類' }
}
