'use strict'

const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const { execFileSync } = require('node:child_process')
const { check, validate } = require('./check.cjs')
const { sheet } = require('./sheet.cjs')

function copyShot(dir, dest, image) {
  const file = path.join(dir, image)
  check(fs.lstatSync(file, { throwIfNoEntry: false })?.isFile(), `缺少截图或文件类型无效：${image}`)
  const bytes = fs.readFileSync(file)
  check(bytes.subarray(0, 8).toString('hex') === '89504e470d0a1a0a', `${image} 不是 PNG`)
  fs.writeFileSync(path.join(dest, image), bytes)
}

async function capture(browser, group, html, png) {
  const width = group.width ?? 1664
  const scale = 1.65
  const page = await browser.newPage({ viewport: { width, height: 900 }, deviceScaleFactor: scale, offline: true })
  try {
    await page.goto(pathToFileURL(html).href)
    const height = await page.evaluate(async scenes => {
      await document.fonts.ready
      await Promise.all(Array.from(document.images, img => img.decode()))
      document.querySelectorAll('.shot img').forEach((img, i) => {
        const { image, size } = scenes[i]
        if (img.naturalWidth !== size[0] || img.naturalHeight !== size[1]) {
          throw new Error(`${image} 实际尺寸 ${img.naturalWidth}×${img.naturalHeight} 与坐标基准 ${size} 不符`)
        }
      })
      for (const el of document.querySelectorAll('body, header, h2, article, aside, figure, .note, .key, footer')) {
        if (el.scrollWidth > el.clientWidth + 1) throw new Error(`排版溢出：${el.innerText.slice(0, 50)}`)
      }
      return Math.ceil(document.body.getBoundingClientRect().height)
    }, group.scenes)
    check(height * scale < 32000, `${group.name} 长图过高，请按场景拆组后重试`)
    await page.screenshot({ path: png, clip: { x: 0, y: 0, width, height }, fullPage: true })
    const bytes = fs.readFileSync(png)
    const pixels = [bytes.readUInt32BE(16), bytes.readUInt32BE(20)]
    check(Math.abs(pixels[0] - width*scale) < 2 && Math.abs(pixels[1] - height*scale) < 2,
      `${group.name} 输出尺寸异常：${pixels}，请检查截断`)
    return pixels
  } finally {
    await page.close()
  }
}

async function render(input, output) {
  check(input && output && process.argv.length === 4, '用法：node render.cjs 标注数据.json 新输出目录')
  check(!fs.existsSync(output), `输出目录已存在，请换新目录保留旧版：${output}`)
  const data = JSON.parse(fs.readFileSync(input, 'utf8'))
  const { targets, report } = validate(data)
  for (const warning of report.warnings) console.warn('需核对：' + warning)
  let chromium
  try {
    chromium = require('playwright').chromium
  } catch (error) {
    throw new Error(`请通过 NODE_PATH 指向已有 Playwright 所在的 node_modules。\n${error.message}`)
  }

  // 只保留本次引用的脱敏图片。所有分组成功后再交付，避免误用半成品。
  const work = fs.mkdtempSync(path.join(path.dirname(output), '.annotation-'))
  try {
    const edit = path.join(work, 'edit')
    const images = path.join(work, 'images')
    fs.mkdirSync(edit)
    fs.mkdirSync(images)
    fs.copyFileSync(input, path.join(edit, 'annotations.json'))
    const files = new Set(data.groups.flatMap(g => g.scenes.map(s => s.image)))
    for (const file of files) copyShot(path.dirname(input), edit, file)

    report.files = []
    const browser = await chromium.launch()
    try {
      for (const [i, group] of data.groups.entries()) {
        const base = String(i+1).padStart(2, '0') + '-' + group.name.replace(/[^\p{L}\p{N}_.-]/gu, '_')
        const html = path.join(edit, base + '.html')
        fs.writeFileSync(html, sheet(data.title, group, targets))
        const pixels = await capture(browser, group, html, path.join(images, base + '.png'))
        report.files.push({ group: group.name, file: base + '.png', pixels })
      }
    } finally {
      await browser.close()
    }
    fs.writeFileSync(path.join(work, 'report.json'), JSON.stringify(report, null, 2) + '\n')
    if (data.groups.length > 1) {
      execFileSync('python3', ['-I', '-m', 'zipfile', '-c', 'images.zip', 'images'], { cwd: work })
    }
    fs.renameSync(work, output)
  } finally {
    fs.rmSync(work, { recursive: true, force: true })
  }
  console.log(`已生成 ${data.groups.length} 组，共 ${report.total} 个目标 Key。请核对 ${output}/report.json 和成图。`)
}

render(...process.argv.slice(2)).catch(error => {
  console.error('出图失败：' + error.message)
  process.exitCode = 1
})
