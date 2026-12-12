/**
 * ego 驱动「role 目标 → 选择器候选」的机检测试（W4）。
 *
 * 守的是这个 diff 新加的那条退路：`loc=role:<角色>[name*="…"]` 对
 * `<button role="option">` 这类非交互元素角色在 0.6.4.28 上没实测过，所以包含匹配时
 * 再准备一条同名 CSS 文本候选。整条旅程里它只会命中一次（命令面板的 `nav-coach-now`
 * 条目），失败一次也很难归因，所以这里直接钉住候选内容与**顺序**：
 *
 * - role 候选必须在前——回退不能悄悄变成主定位，否则 #410 那类「按可访问名定位」的
 *   语义就退化成按文本定位了；
 * - 精确匹配（`match: 'exact'`）不许多给候选：那条 CSS 只认文本包含，会把
 *   「保存目标」和「保存目标并发送」混成一条；
 * - 带 level 的 heading 只走标签等价物（ego 的 `loc=role` 没有 level）。
 *
 * 判据是纯函数，不需要起浏览器：`node --test` 直接跑。
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { egoRoleSelectors, escapeAttr } from './ego.mjs'

describe('ego role 目标的候选选择器', () => {
  it('精确匹配只给 role 候选，按可访问名', () => {
    assert.deepEqual(
      egoRoleSelectors({ role: 'button', name: '保存目标', match: 'exact' }),
      ['loc=role:button[name="保存目标"]'],
    )
  })

  it('包含匹配先给 role 候选，再给一条同名 CSS 文本退路', () => {
    assert.deepEqual(
      egoRoleSelectors({ role: 'option', name: '一次坐下的 30 分钟计划', match: 'substring' }),
      [
        'loc=role:option[name*="一次坐下的 30 分钟计划"]',
        'css=[role="option"]:has-text("一次坐下的 30 分钟计划") >> nth=0',
      ],
    )
  })

  it('没有 match 时不加退路：只有明确要包含匹配才放宽', () => {
    assert.deepEqual(
      egoRoleSelectors({ role: 'link', name: '开始' }),
      ['loc=role:link[name="开始"]'],
    )
  })

  it('带 level 的标题退回标签等价物，不产生 role 候选', () => {
    assert.deepEqual(
      egoRoleSelectors({ role: 'heading', name: '现在', level: 1 }),
      ['css=h1:text-is("现在")'],
    )
  })

  it('名字里的引号与反斜杠在选择器里加倍，退路不会被名字截断', () => {
    assert.equal(escapeAttr('a"b\\c'), 'a\\"b\\\\c')
    const [roleSelector, cssFallback] = egoRoleSelectors({
      role: 'option',
      name: '他说"目标"',
      match: 'substring',
    })
    assert.equal(roleSelector, 'loc=role:option[name*="他说\\"目标\\""]')
    assert.equal(cssFallback, 'css=[role="option"]:has-text("他说\\"目标\\"") >> nth=0')
  })
})
