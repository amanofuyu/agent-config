'use strict'

// 只使用 Node 内置测试工具，离线检查覆盖统计和标注几何。
const test = require('node:test')
const assert = require('node:assert/strict')
const { validate } = require('../skills/i18n-annotation/scripts/check.cjs')
const { sheet } = require('../skills/i18n-annotation/scripts/sheet.cjs')

function example() {
  const scene = {
    title: '添加', section: '列表', path: '首页 / 资料', image: 'add.png',
    kind: '合成示例', size: [800, 600],
    marks: [{ key: 'limit', box: [40, 40, 100, 24] }, { key: 'cancel', box: [320, 500, 64, 30] }]
  }
  return {
    title: '资料', source: '合成数据',
    targets: [
      { key: 'limit', zh: '至多 {n} 个', en: 'Up to {n}' },
      { key: 'cancel', zh: '取消', en: 'Cancel' },
      { key: 'disabled', zh: '已停用', en: null }
    ],
    groups: [{
      name: '文件', scenes: [scene, { ...scene, title: '修改', marks: [scene.marks[1]] }],
      unplaced: [{ key: 'disabled', status: '未截到', note: '无停用样例' }]
    }]
  }
}

test('复用词条按 Key 去重，逐场保留，缺图与跨状态分列', () => {
  const data = example()
  data.groups[0].unplaced.push({ key: 'cancel', status: '未截到', note: '缺少移动端' })
  const { report } = validate(data)
  assert.equal(report.total, 3)
  assert.deepEqual(report.byStatus, { 可见: ['limit', 'cancel'], 未截到: ['disabled', 'cancel'] })
  assert.deepEqual(report.overlap, ['cancel'])
  assert.equal(report.entries.length, 5)
  assert.equal(report.warnings.length, 1)
  data.targets[0].en = 'Up to {max}'
  assert.equal(validate(data).report.warnings.length, 2)
})

test('阻止重复目标、遗漏、额外 Key 和同场重复', () => {
  const data = example()
  const group = data.groups[0]
  const marks = group.scenes[0].marks
  marks.push(marks[0])
  assert.throws(() => validate(data), /重复标注 limit/)
  marks.pop()
  group.unplaced.pop()
  assert.throws(() => validate(data), /遗漏.*disabled/)
  group.unplaced.push({ key: 'other', status: 'SEO', note: '站点标题' })
  assert.throws(() => validate(data), /范围外.*other/)
  data.targets.push(data.targets[0])
  assert.throws(() => validate(data), /重复 Key/)
})

test('拦截越界、放大区错位、框重叠及固定方向遮挡，自动方向可避让', () => {
  const data = example()
  const group = data.groups[0]
  const scene = group.scenes[0]
  const render = () => sheet(data.title, group, validate(data).targets)
  scene.zoom = [0, 0, 40, 40]
  assert.throws(render, /放大区/)
  delete scene.zoom
  scene.marks[0].box = [760, 0, 60, 20]
  assert.throws(render, /越界/)
  scene.marks[0].box = [300, 500, 50, 20]
  assert.throws(render, /重叠/)
  scene.marks[0].box = [260, 500, 50, 20]
  scene.marks[0].side = 'right'
  assert.throws(render, /遮挡/)
  delete scene.marks[0].side
  assert.doesNotThrow(render)
})
