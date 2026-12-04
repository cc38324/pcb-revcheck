# 从网表绘制嘉立创专业版原理图

独立布局与 SVG 使用 Python 3.11+ 标准库。原生绘制需要已安装、可执行的嘉立创 EDA 专业版 `lceda-pro`，本流程以 4.1.69 验证。[官方 CLI 文档](https://prodocs.lceda.cn/cn/api/guide/cli.html)

## 输入

- 一份已核对的嘉立创专业版文件夹工程（一个原理图和它的图页）。提取的仅是位号、器件属性、库定义、符号单元和明确的不连接引脚，不继承图页、器件摆放、原图框或线条。
- 与此工程对应的原生嘉立创 JSON 网表（`sch_ManufactureData.getNetlistFile` 的 `JLCEDA` 格式）。也接受脚本保存的紧凑形式 `{"parts":["R1"],"pins":[["R1","1","VIN"]]}`。网表里的脚号是器件上的编号，不是符号内部记录 ID。
- 按用途自定的 JSON 分组。每组有 `id`、`title` 和一组 `anchors` 位号，或唯一归属的 `net_patterns`（支持 `*`、`?`）。共享的 GND、3V3 等不作为分组依据。组的顺序就是图纸的阅读顺序，`paper` 可用 `A3` 或 `A4`。未识别的字段会被拒绝。

也可直接提供 `circuit.json` 和 `catalog.json`。`circuit.json` 存 `schema: 1`、`project`、`parts`，每个器件存 `ref`、`mpn`、`value`、`units`、`nets`（脚号到网名）、`nc`。`units` 只放 `device`、`symbol`、可选 `footprint` 和 `unit`，以 UUID 或单元名引用库。`catalog.json` 的 `documents` 保存按 UUID 索引的 `SYMBOL`、`DEVICE`、`FOOTPRINT` 定义，坐标均为库局部坐标。整板装配位置和旧图页不属于输入格式。

## 从项目到 SVG

以下命令在仓库根目录运行。把输入换成自己的工程及网表。MP157 的分组文件仅包含功能意图，不含该样板的网表、库文件和坐标。

```powershell
$sch = "skills/easyeda-cli-schematic"
python "$sch/scripts/circuit_input.py" D:/path/to/reference.eprj3 --native-netlist D:/path/to/native.net --name MP157-Python --out out/fresh/input
python "$sch/scripts/layout.py" out/fresh/input/circuit.json --catalog out/fresh/input/catalog.json --rules "$sch/assets/mp157-groups.json" --out out/fresh/plan.json
python "$sch/scripts/native.py" out/fresh/plan.json --circuit out/fresh/input/circuit.json --catalog out/fresh/input/catalog.json --out out/fresh/MP157-Python
python "$sch/scripts/preview_svg.py" out/fresh/MP157-Python --out out/fresh/view
```

输出工程用新的目录，目录名与 `--name` 相同。`--name` 采用英文、数字、连字符或下划线。`lceda-pro` 不在 PATH 时给 `native.py` 传 `--cli`。Python 先从库实例化符号和 NC，再由官方原理图 API 绘制导线、设置网名和标签、创建图框和文字、保存。输出的 `.eprj3` 是可编辑原理图工程，不包含原 PCB。官方网表用来验收，SVG 是快速预览，两者不能相互替代。

`native.py` 返回 `0` 才算通过。打开输出工程的 `cli-audit/verification.json`，确认 `ok`、`exact_pin_net_match`、`placement_match` 和 `same_parts` 为 `true`，`missing_nc`、`extra_nc`、`differences` 都为空。原生调用失败时保留错误和分页调用记录，从另一个新目录重跑。`view/index.html` 可离线浏览所有图页，`svg-report.json` 单独记录未绘制的图元，不把缺失图元说成没有差异。

## 验证范围

- 重复规划，同一输入应得到同一 Python 计划。旧图重排或移动不能进入新计划。相异网络交叉、连接被标 NC、找不到实际引脚或器件超出版面时拒绝继续。
- 自动布局优先保证拓扑、占用空间和名称正确。高密度器件、大量重复供电脚和跨页连接会保留短线标签，不能当成人工逐网优化或生产签核。
- 代码自测运行 `python -m unittest discover -s tests -p test_cli_schematic_layout.py -v`，无需 EDA 客户端。正式可编辑交付还需上面的 CLI 保存及重开验收。
