# 技术选型

工程记录是文本，首版的核心任务是可靠地归并、比较和复现，而不是刷新画布。选择 Python 标准库做 CLI，浏览器显示只消费整理后的验收结果和几何数据。

| 任务 | 选择 | 原因 |
| --- | --- | --- |
| 读工程、比较、CI 验收 | Python | 已有 Python 3.12，不用安装 UI 或 EDA 就能运行接受/拒绝案例 |
| 小到中等范围的 PCB 差异预览 | SVG | 可放大，可标记层、位号和变更位置。预览和矢量导出共用画法 |
| 点选、查看层、改版联动 | 需要时加 TypeScript | 对图元数据和交互状态有类型检查。不把解析器再写一遍 |
| 位图截图 | Chromium 无头模式或 Playwright | 用相同 SVG / HTML 固定窗口和缩放输出 PNG，不用截系统桌面 |

如果后续要画整板，先定义与 UI 无关的毫米坐标、图层和图元，再画板框、焊盘、走线，最后叠加变更标记。大板出现性能瓶颈再测 Canvas 2D，不先引入第二套渲染器。如果「画板」指编辑原理图或布线，它是独立能力，不是切换绘图库就能做到的事。本项目先做只读验收与定位。

参考 [SVG viewBox](https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Attribute/viewBox)、[Chrome 无头截图](https://developer.chrome.com/docs/automation-and-testing/headless-cli) 和 [Playwright 截图](https://playwright.dev/docs/screenshots)。
