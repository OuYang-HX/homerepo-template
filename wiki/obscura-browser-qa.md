---
tags:
  - 工程验收
aliases:
  - 移动网页验收
---

# Obscura 与 Codex 内置浏览器的网页验收经验

Obscura 适合用固定数据反复检查页面尺寸、元素位置和溢出。能使用 Codex `@Browser` 时，适合在共享预览里和用户一起看页面、试交互、对着界面改。中文排版和颜色以接近用户实际使用环境的浏览器为准。

## 验收时怎么用

1. 用 Obscura 打开固定数据的页面。在 320 和 390 CSS 像素宽度检查横向溢出、内容区与底栏的位置。切换页面或触发重新渲染后，复查同一组断言和控件状态。
2. 用可见浏览器在相同数据和视口下检查中文、换行、颜色和交互。有 Codex `@Browser` 就用共享预览边看边改，需要排查控制台或网络请求时再用开发者模式。也可使用项目指定的浏览器复核。

## 这次实际发现的问题

- **底栏挡住内容时，页面仍可能没有横向溢出。** 端到端检查同时验证页面没有横向溢出，以及 `main.getBoundingClientRect().bottom <= nav.getBoundingClientRect().top + 2`。`2` 是本次允许的 CSS 像素误差，`main` 对应独立滚动的内容区。把固定定位的底栏移回 Flex 容器的正常布局后，两种宽度下内容区底边和底栏顶边都对齐了。
- **窄屏卡片可能留出大片空白。** 320 像素宽度下，部分内容卡片用 Grid 排版时被拉高。改用 Flex 行列布局后恢复正常。截图能暴露这类问题，也可以读取卡片尺寸验证修复。
- **DOM 文字可读时，截图仍可能显示方块。** 截图中出现中文方块时，`textContent` 仍可能返回原文。遇到这种情况可继续用 Obscura 检查元素几何，再用 Chromium 核对中文字体、行高和深色模式。

## Obscura 的连接细节

- 本地 HTTP 页面可用 `obscura --allow-private-network fetch '<本地页面 URL>' --screenshot page.png` 快速截图。需要检查特定移动视口时，用 `serve` 启动 CDP，显式设置宽度、高度和设备像素比。
- 这次直接连接 `/devtools/page/...` 时，`Page.navigate` 和 `Emulation.setDeviceMetricsOverride` 返回 `-32601`。改连 `/devtools/browser`，调用 `Target.createTarget`，再用 `Target.attachToTarget` 并设置 `flatten: true`。后续在 `Page`、`Emulation` 和 `Runtime` 消息的顶层带上返回的 `sessionId`，就能正常导航、读取 DOM 并截图。
