# 生成、比赛图签和交付

## 构建设计

需要 Python 3.11+ 和 EasyEdaTool；读取 PDF 或位图才需要 `python -m pip install PyMuPDF Pillow`。设计模板用 EasyEdaTool TOML/JSON。将已核对的符号和封装写入各器件，每个器件指定一个 `group`，每个 `[[blocks]]` 给能读懂的标题。不要省掉真实的新项目名称。

```powershell
python "$skill/scripts/schematic.py" design.toml --reference out/reference.normalized.json --out out/SchematicReview --pdf
```

也可给 `--footprint out/footprint.json` 加入或替换该同名封装，给多个封装时重复参数。设计里若已经包含确认过的 `nets`，省略 `--reference`。使用公司 PartsLib、立创 C 编号等时，用 `--library` 显式选该项目草稿库。由脚本把网表或封装合并进生成设计时，依赖外部文件的相对路径应先改为相对于项目可定位的路径或绝对路径。复杂现有工程优先在拷贝上用本地工具支持的增量方式，只修改任务需要的功能块。

脚本用 `gen --layout pages` 输出可编辑 `.eprj3`，生成器附带的是未布线 PCB 占位。结果目录 `schematic-review/` 包含逐脚重导的网表、ERC、分块接口、布局核对和组合结果。若报告不是 `ok: true`，未完成的验收应保留，不把输出工程说成已通过。`pcb-revcheck dfm` 是后续完成 PCB 后的独立检查。

## 右下角比赛图签

每一页在右下角图签保留原生表格结构、页码、版本及其它字段，在原生图签区域写入可编辑文字：

```text
嘉立创AI驱动硬件开发
工具生态热身赛。参赛人 陈晶
项目名称 实际项目名
```

脚本默认从 `.eprj3` 读取项目名，不印星号占位，保留原有页标题。上述文字也进入离线 PDF，而非只在交付报告里出现。EasyEdaTool 的离线 PDF 渲染只画标题栏外框和新增可编辑文字，不渲染原始表格的内部网格、页码和版本；这些字段仍在原生工程，查看完整图签请用嘉立创客户端。已有 EasyEdaTool A4/A3 原生图框仅补图签时，输出到新的副本。外部自定义或缺少原生图框的工程，不猜图签位置；用所在工程的标题栏配置并核对导出效果。

```powershell
python "$skill/scripts/titleblock.py" existing-project --out out/ContestCopy
```

输出前检查每页的页码、功能框位置和右下角文字无重叠、缺字或裁切。用读取后的网表和 ERC 核对实际电气连接。若需投板，再按完整 PCB/DFM 和制造文件门禁检查。项目页结构和图元可参考两套官方 skill。[EasyEDA Format Skill](https://github.com/easyeda/easyeda-format-skill) · [EasyEDA EPRJ3 Skill](https://github.com/easyeda/easyeda-eprj3-skill)

## 复现 555 样例

先确保 `out` 存在，未创建目标文件和工程目录时运行：

```powershell
python "$skill/scripts/land_pattern.py" build "$skill/assets/ne555-land-pattern.json" --out out/ne555-footprint.json
python "$skill/scripts/schematic.py" "$skill/assets/ne555-design.toml" --reference "$skill/assets/ne555-reference.json" --footprint out/ne555-footprint.json --out out/555-contest --pdf
```

预期工程的功能块为「电源输入与去耦」「555 定时与振荡」「输出与负载」。导出 21 个已分配网络的引脚，CONT（U1.5）为显式 NC。输出的 PDF 包含比赛图签。样例电路以 TI 图 6-5 的 5 V 条件为例，图中 R_L 保留为 VCC 到 OUT；额外增加电源输入、输出两个连接器。这是复现输入链和图签的例子，不是已验证的量产板。[TI NE555 参考原理图，第 12 页](https://www.ti.com/lit/ds/symlink/ne555.pdf#page=12)
