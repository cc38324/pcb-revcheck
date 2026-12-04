# 技术选型

工程记录是文本，Python 标准库负责归并、比较和制造检查。预览只消费整理后的几何数据，不负责解析 EDA 记录。

| 任务 | 选择 | 原因 |
| --- | --- | --- |
| 读工程、比较、CI 验收 | Python | 已有 Python 3.12，不用安装 UI 或 EDA 就能运行接受/拒绝案例 |
| 小到中等范围的 PCB 差异预览 | SVG | 可放大，可标记层、位号和变更位置。预览和矢量导出共用画法 |
| 点选、查看层、改版联动 | 需要时加 TypeScript | 对图元数据和交互状态有类型检查。不把解析器再写一遍 |
| 位图截图 | Chromium 无头模式或 Playwright | 用相同 SVG / HTML 固定窗口和缩放输出 PNG，不用截系统桌面 |

制造检查在同一份活动记录上解析元件、封装实例、焊盘、钻孔和板边，统一使用毫米与 Y 向上。无法解析内嵌封装时返回输入错误，不把未知几何当通过。网表比较仍不依赖物理封装，旧的最小网表示例可继续检查。

CAD 可选插件统一输出毫米几何。DXF 经 ezdxf 解码，DWG 先交给外置 LibreDWG 转为临时 DXF，再走相同的图层分类、闭环检查、预览与写盘路径。Skill 的原位导入在目标 Git 主分支校验后，只向原 PCB 追加记录和删除标记，并同步该 PCB 的索引版本。原理图、封装和走线记录保留。 [ezdxf 的 DXF 单位说明](https://ezdxf.readthedocs.io/en/stable/howto/document.html)

参考 [SVG viewBox](https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Attribute/viewBox)、[Chrome 无头截图](https://developer.chrome.com/docs/automation-and-testing/headless-cli) 和 [Playwright 截图](https://playwright.dev/docs/screenshots)。
