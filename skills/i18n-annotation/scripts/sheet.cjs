'use strict'

const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const { check } = require('./check.cjs')
const css = readFileSync(join(__dirname, 'sheet.css'), 'utf8')
const escape = value => value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
const number = i => String(i).padStart(2, '0')

function intersects([x, y, w, h], [a, b, c, d]) {
  return x < a+c && a < x+w && y < b+d && b < y+h
}

// 用同一缩放比例绘图。每条连线和编号占用一个矩形，避开所有目标框和已有编号。
function overlay(scene, width, ids) {
  const { marks, size, title } = scene
  const scale = width / size[0]
  const height = size[1] * scale
  const boxes = marks.map(m => m.box.map(n => n * scale))
  const occupied = [...boxes]
  const draw = boxes.map(([x, y, w, h], i) => {
    const { key, side } = marks[i]
    const label = ids.get(key)
    const pw = 16 + label.length * 9, ph = 25, gap = 16
    const cx = x+w/2, cy = y+h/2
    const options = {
      right: [x+w, cy-ph/2, pw+gap, ph, x+w+gap, cy-ph/2, x+w, cy],
      left: [x-gap-pw, cy-ph/2, pw+gap, ph, x-gap-pw, cy-ph/2, x, cy],
      top: [cx-pw/2, y-gap-ph, pw, ph+gap, cx-pw/2, y-gap-ph, cx, y],
      bottom: [cx-pw/2, y+h, pw, ph+gap, cx-pw/2, y+h+gap, cx, y+h]
    }
    check(!boxes.some((other, j) => j !== i && intersects(boxes[i], other)),
      `${title} / ${key} 标注框重叠，请缩小到实际文字或拆场景`)
    const position = (side ? [options[side]] : Object.values(options)).find(area => {
      const [a, b, c, d] = area
      return a >= 2 && b >= 2 && a+c <= width-2 && b+d <= height-2 &&
        !occupied.some((other, j) => j !== i && intersects(area, other))
    })
    check(position, `${title} / ${key} 编号或连线会越界或遮挡，请调整 side、图宽或拆场景`)
    occupied.push(position)
    const [, , , , left, top, startX, startY] = position
    const mx = left+pw/2, my = top+ph/2
    const rect = `x="${x}" y="${y}" width="${w}" height="${h}" rx="3"`
    return `<rect ${rect} fill="none" stroke="white" stroke-width="4" opacity=".85"/>
      <rect ${rect} fill="#0080ff08" stroke="#1058d0" stroke-width="2"/>
      <line x1="${startX}" y1="${startY}" x2="${mx}" y2="${my}" stroke="#185abf" stroke-width="2"/>
      <rect x="${left}" y="${top}" width="${pw}" height="${ph}" rx="6" fill="#205bbf" stroke="white"/>
      <text x="${mx}" y="${my+5}" fill="white" font-family="Arial" font-size="15" font-weight="bold" text-anchor="middle">${label}</text>`
  })
  return `<svg viewBox="0 0 ${width} ${height}">${draw.join('\n')}</svg>`
}

function zoom({ image, size, zoom }) {
  if (!zoom) return ''
  const [x, y, w, h] = zoom
  return `<div class="zoom"><small>局部放大</small><div style="aspect-ratio:${w}/${h}">
    <img src="${image}" style="width:${size[0]/w*100}%;left:${-x/w*100}%;top:${-y/h*100}%"></div></div>`
}

function sheet(title, group, targets) {
  const { name, scenes, width = 1664, unplaced = [] } = group
  const ids = new Map()
  function note({ key, status = '可见', note }) {
    if (!ids.has(key)) ids.set(key, number(ids.size + 1))
    const { zh, en } = targets.get(key)
    return `<div class="note"><div class="key"><b>${ids.get(key)}</b><span>${escape(key)}</span></div>
      <div class="zh">${escape(zh ?? '〔中文缺失〕')}</div>
      <div class="en" lang="en">${escape(en ?? '〔英文缺失〕')}</div>
      ${status === '可见' ? '' : `<div class="status">${status}</div>`}
      ${note ? `<div class="hint">${escape(note)}</div>` : ''}</div>`
  }
  let section, index = 0
  const heading = label => `<h2><b>${number(++index)}</b>${escape(label)}</h2>`
  const rows = scenes.map(scene => {
    const head = section === scene.section ? '' : heading(scene.section)
    section = scene.section
    const notes = scene.marks.map(note).join('\n')
    const shotWidth = Math.min(scene.maxWidth ?? Infinity, (width - 96) * 0.64 - 56)
    return `${head}<article><figure>
      <div class="path">${escape(scene.path)}<small>${scene.kind}</small></div>
      <div class="shot" style="width:${shotWidth}px"><img src="${scene.image}" alt="界面截图">
        ${overlay(scene, shotWidth, ids)}</div></figure>
      <aside><h3>${escape(scene.title)}</h3>${notes}${zoom(scene)}</aside></article>`
  })
  if (unplaced.length) {
    rows.push(heading('无截图词条'), `<article class="extra">${unplaced.map(note).join('\n')}</article>`)
  }
  return `<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
    <title>${escape(title)} · ${escape(name)}</title><style>${css}</style>
    <body style="width:${width}px"><header><div><strong>${escape(title)}</strong>
    <h1>${escape(name)} · 多语言标注</h1></div>
    <div class="stats">${ids.size} 个 Key　·　${scenes.length} 个场景</div></header>
    ${scenes.length ? '<div class="cols"><span>页面入口与显示位置</span><span>翻译 Key　 /　 简体中文　 /　 英语</span></div>' : ''}
    ${rows.join('\n')}
    <footer>本组按 Key 去重，同一编号对应同一词条。<strong>${escape(title)}</strong></footer></body></html>`
}

module.exports = { sheet }
