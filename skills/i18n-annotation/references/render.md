# 离线出图

在独立工作目录放入脱敏 PNG 和 UTF-8 的 `annotations.json`。以下为格式示例，坐标需按实际图片量取。

```json
{
  "title": "协作空间 / 成员管理",
  "source": "示例版本，目标来自成员管理调用点及中英文词表。邀请弹窗用示例数据。",
  "targets": [
    {"key": "invite.limit", "zh": "最多邀请 {count} 人", "en": "Invite up to {count} people"},
    {"key": "dialog.dismiss", "zh": "关闭", "en": "Close"},
    {"key": "invite.expired", "zh": "邀请已过期", "en": null}
  ],
  "groups": [{
    "name": "邀请成员",
    "scenes": [{
      "section": "发送邀请",
      "path": "工作台 / 成员 / 邀请",
      "title": "选择成员时显示剩余名额",
      "kind": "页面示例",
      "image": "invite.png",
      "size": [1280, 800],
      "marks": [
        {"key": "invite.limit", "box": [426, 301, 155, 28], "note": "count 是本次可邀请的人数。"},
        {"key": "dialog.dismiss", "box": [853, 210, 28, 28], "status": "仅定位控件", "note": "关闭按钮的读屏名称。"}
      ],
      "zoom": [380, 280, 320, 75]
    }],
    "unplaced": [
      {"key": "invite.expired", "status": "未截到", "note": "打开过期邀请链接时提示，暂无对应截图。"}
    ]
  }]
}
```

- `title` 为需求或业务背景，`source` 记录实际基线、调用点、词典和采集依据，只在本地保留。可在每个场景附加 `source` 记素材版本、状态和定位方法。不要记录凭据或敏感信息。
- `targets` 按完整 Key 全局唯一，中文或英语缺失用 `null`，不得用回退语言或自行翻译填充。脚本提示常见花括号和 printf 变量差异，复杂 ICU、富文本、复数、转义、运行时替换和缺失译文须回查。实际词典有问题仍按原文保留并报告。
- `groups` 的每一项出一张图。组内按 `scenes` 顺序排，连续相同的 `section` 共用分区。组内同 Key 共用编号。用 `path` 写面向使用者的入口，`title` 区分状态。相同语境同一 Key 只标一次。跨组或跨场景可重复。按需调整组的 `width`（默认 1664，1100–3000 CSS 像素），竖屏或窄图用场景的 `maxWidth` 限宽。
- `kind` 选「实际页面」「页面示例」（真实页面用 Mock 数据）「组件示例」「提供截图」或「合成示例」。合成图仅用于演示或用户明确要求的示意。图名限英文字母、数字、点、下划线、连字符，后缀 `.png`。用普通文件，避免链接。
- `size` 是原图像素宽高。`box` 和可选 `zoom` 均从原图左上角量取 [左, 上, 宽, 高]，框在文字外围留少许空隙。DOM 视口截图可按 (视口坐标 − 截图起点) × 原图宽 / 截取区域 CSS 宽换算，纵向同理。整页、嵌套滚动和固定定位按实际截图原点校正。局部放大需完整包含目标，裁剪范围应小于主图的一半左右，检查实际倍率。自动避让仅考虑已标框和编号，可用 `side` 指定 right、left、top、bottom，避免挡住未标的关键内容。
- `marks` 默认「可见」，仅读屏但可定位时填「仅定位控件」。无图项放该组 `unplaced`，用「SEO」「未接入」「未截到」「仅读屏」或「待核实」。无图组写 `scenes: []`。除可见外均需 `note`，同 Key 多种状态需写清适用场景。

## 执行和复查

复用可信的 Node、Playwright 和匹配的 Chromium，确认正常显示中文。多组打包用 Python 3 标准库。可从已有项目或本机缓存查找 `playwright/package.json`，核对版本、来源和浏览器后把其上两级目录（`node_modules`）设为 `NODE_PATH`。不需要启动服务。以下在数据目录执行，按实际环境替换路径。

```bash
export NVM_DIR="$HOME/.nvm" && . "$NVM_DIR/nvm.sh"
export NODE_PATH="/path/to/node_modules"
node "$HOME/.agents/skills/i18n-annotation/scripts/render.cjs" annotations.json ./v1
```

输出目录应尚不存在，父目录应已存在。检查失败按提示修正对应场景。长图超过渲染上限时调布局或按业务分组并说明。依赖缺失时先找已有环境，必要时保留数据并明确尚未出图。

- `images/` 是高清成图，多组另有 `images.zip`。核对包内组名和图数。
- `edit/` 内保留可编辑 HTML、所引用的脱敏原图和 `annotations.json`，移动时整目录保留。接续以该 JSON 为准，向新目录重绘。只手改 HTML 的内容重绘时不会自动带入。
- `report.json` 的 `total` 是目标 Key 去重数，`entries` 为逐场记录，`byStatus` 按状态去重，`overlap` 是跨状态 Key，不能直接相加。`warnings` 提醒核对字典。脚本比较的是输入清单与标注的集合，无法发现清单本身遗漏或同一 Key 少了一个语境，也无法识别图中实际文字。对照独立清单、词典和成图完成复核。
