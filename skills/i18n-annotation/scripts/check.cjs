'use strict'

function check(ok, message) {
  if (!ok) throw new Error(message)
}

function text(value, field) {
  check(typeof value === 'string' && value.trim(), `缺少或无效的 ${field}`)
}

function list(value, field) {
  check(Array.isArray(value) && value.length, `${field} 应为非空数组`)
  return value
}

function variables(value) {
  return (value.match(/\{\{?\s*[\w.-]+\s*\}\}?|%(?:\d+\$)?[sdif]/g) || []).sort()
}

function rectangle(box, [width, height], label) {
  check(Array.isArray(box) && box.length === 4 && box.every(Number.isFinite), `${label} 坐标无效`)
  const [x, y, w, h] = box
  check(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= width && y + h <= height,
    `${label} 范围越界或为空：${box}，原图 ${width}×${height}`)
}

function validate(data) {
  text(data.title, 'title')
  text(data.source, 'source')
  const targets = new Map()
  const warnings = []
  for (const item of list(data.targets, 'targets')) {
    const { key, zh, en } = item
    text(key, 'key')
    check(key === key.trim() && !targets.has(key), `重复 Key 或两端有空格：${key}`)
    for (const [lang, value] of Object.entries({ zh, en })) {
      if (value === null) warnings.push(`${key} 缺少${lang === 'zh' ? '中文' : '英文'}`)
      else text(value, `${key}.${lang}（词典缺失请显式写 null）`)
    }
    if (zh && en && JSON.stringify(variables(zh)) !== JSON.stringify(variables(en))) {
      warnings.push(`${key} 中英文变量可能不一致：${variables(zh)} / ${variables(en)}`)
    }
    targets.set(key, item)
  }

  const entries = []
  const names = new Set()
  for (const group of list(data.groups, 'groups')) {
    const { name, scenes, unplaced = [], width = 1664 } = group
    text(name, '组名')
    check(!names.has(name), `重复分组：${name}`)
    names.add(name)
    check(Number.isInteger(width) && width >= 1100 && width <= 3000, `${name} 图宽应为 1100–3000`)
    check(Array.isArray(scenes) && Array.isArray(unplaced) && scenes.length + unplaced.length,
      `${name} 需填写 scenes，缺图词条列入 unplaced`)
    const seen = new Set()
    function add(mark, status, scene) {
      const { key, note } = mark
      check(targets.has(key), `${name} / ${scene} 出现范围外 Key：${key}`)
      const id = JSON.stringify([scene, key, status])
      check(!seen.has(id), `${name} / ${scene} 重复标注 ${key}`)
      seen.add(id)
      if (note !== undefined || status !== '可见') text(note, `${key} 的说明 note`)
      entries.push({ group: name, scene, key, status })
    }
    for (const scene of scenes) {
      const { title, path, section, image, kind, size, marks, zoom, maxWidth } = scene
      for (const [field, value] of Object.entries({ title, path, section, image })) text(value, `${name}.${field}`)
      check(['实际页面', '页面示例', '组件示例', '提供截图', '合成示例'].includes(kind), `${title} 需注明截图来源 kind`)
      check(/^[\w.-]+\.png$/.test(image), `${title} 请使用同目录下的简单 PNG 文件名`)
      check(Array.isArray(size) && size.length === 2 && size.every(n => Number.isInteger(n) && n > 0),
        `${title} 需填写原图像素尺寸 size`)
      if (maxWidth !== undefined) check(Number.isInteger(maxWidth) && maxWidth > 0, `${title} maxWidth 无效`)
      const keys = new Set()
      for (const mark of list(marks, `${title}.marks`)) {
        const { key, box, status = '可见', side } = mark
        check(!keys.has(key), `${title} 重复标注 ${key}`)
        keys.add(key)
        check(['可见', '仅定位控件'].includes(status), `${key} 截图状态无效`)
        if (side !== undefined) check(['right', 'left', 'top', 'bottom'].includes(side), `${key} 方向无效`)
        rectangle(box, size, `${title} / ${key}`)
        add(mark, status, [section, path, title])
      }
      if (zoom !== undefined) {
        rectangle(zoom, size, `${title} 放大区`)
        const [x, y, w, h] = zoom
        check(marks.some(({ box: [a, b, c, d] }) => a >= x && b >= y && a+c <= x+w && b+d <= y+h),
          `${title} 放大区未完整包含任一标注`)
      }
    }
    for (const mark of unplaced) {
      check(['SEO', '未接入', '未截到', '仅读屏', '待核实'].includes(mark.status), `${mark.key} 缺图状态无效`)
      add(mark, mark.status, null)
    }
  }
  const covered = new Set(entries.map(e => e.key))
  const missing = [...targets.keys()].filter(key => !covered.has(key))
  check(!missing.length, `遗漏目标 Key，请补场景或注明缺图原因：${missing.join('、')}`)
  const byStatus = {}
  for (const status of new Set(entries.map(e => e.status))) {
    byStatus[status] = [...new Set(entries.filter(e => e.status === status).map(e => e.key))]
  }
  const overlap = [...targets.keys()].filter(key => Object.values(byStatus).filter(keys => keys.includes(key)).length > 1)
  return { targets, report: { total: targets.size, byStatus, overlap, warnings, entries } }
}

module.exports = { check, validate }
