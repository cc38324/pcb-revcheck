# 从网表绘制嘉立创专业版原理图

独立布局与 SVG 使用 Python 3.11+ 标准库。原生绘制需要已安装、可执行的嘉立创 EDA 专业版 `lceda-pro`，本流程以 4.1.69 验证。[官方 CLI 文档](https://prodocs.lceda.cn/cn/api/guide/cli.html)

## 输入

- 一份已核对的嘉立创专业版文件夹工程（一个原理图和它的图页）。提取的仅是位号、器件属性、库定义、符号单元和明确的不连接引脚，不继承图页、器件摆放、原图框或线条。
- 与此工程对应的原生嘉立创 JSON 网表（`sch_ManufactureData.getNetlistFile` 的 `JLCEDA` 格式）。也接受脚本保存的紧凑形式 `{"parts":["R1"],"pins":[["R1","1","VIN"]]}`。网表里的脚号是器件上的编号，不是符号内部记录 ID。
- 按用途自定的 JSON 分组。每组有 `id`、`title` 和一组 `anchors` 位号，或唯一归属的 `net_patterns`（支持 `*`、`?`）。可用 `members` 补充已确认的位号。用 `unit_members` 写明“位号/库单元名”可将同一多单元器件的不同单元分到不同功能，但仍保留一个电气位号。用 `new_page: true` 给关键系统单独开页，用 `note` 保存单行工程备注。组的顺序就是图纸的阅读顺序，`paper` 可用 `A3` 或 `A4`。

也可直接提供 `circuit.json` 和 `catalog.json`。`circuit.json` 存 `schema: 1`、`project`、`parts`，每个器件存 `ref`、`mpn`、`value`、`units`、`nets`（脚号到网名）、`nc`。`units` 只放 `device`、`symbol`、可选 `footprint` 和 `unit`，以 UUID 或单元名引用库。`catalog.json` 的 `documents` 保存按 UUID 索引的 `SYMBOL`、`DEVICE`、`FOOTPRINT` 定义，坐标均为库局部坐标。整板装配位置和旧图页不属于输入格式。

## 从项目到 SVG

以下命令在仓库根目录运行。把输入换成自己的工程、网表及功能分组。仓库内的 [STM32MP157 样例](../../../examples/stm32mp157/README.md) 在 `hardware/` 提供可打开的工程，在 `spec/` 提供网表和分组。分组只表达功能意图，不含旧版坐标。

```powershell
$sch = "skills/easyeda-cli-schematic"
python "$sch/scripts/circuit_input.py" D:/path/to/reference.eprj3 --native-netlist D:/path/to/native.net --name MP157-Python --out out/fresh/input
python "$sch/scripts/layout.py" out/fresh/input/circuit.json --catalog out/fresh/input/catalog.json --rules D:/path/to/groups.json --out out/fresh/plan.json
python "$sch/scripts/native.py" out/fresh/plan.json --circuit out/fresh/input/circuit.json --catalog out/fresh/input/catalog.json --out out/fresh/MP157-Python
python "$sch/scripts/preview_svg.py" out/fresh/MP157-Python --out out/fresh/view
```

输出工程用新的目录，目录名与 `--name` 相同。`--name` 采用英文、数字、连字符或下划线。`lceda-pro` 不在 PATH 时给 `native.py` 传 `--cli`。Python 从库实例化符号和 NC，官方原理图 API 放置导线、接点、电源标识、图框和文字，再逐页保存。输出的 `.eprj3` 是可编辑原理图工程，不包含原 PCB。官方网表用来验收，SVG 是快速预览，两者不能相互替代。[导线创建 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivewire.create.html) · [电源标识 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivecomponent.createnetflag.html)

`--audit-dir` 可将日志放在样例的忽略目录。给 `--contest-title` 则按实际项目名在每页右下角写入并读回比赛图签。`--erc` 额外报告客户端 ERC，布尔值、详细结果及不可用状态分开表示。

`native.py` 返回 `0` 才算通过。打开输出工程的 `cli-audit/verification.json`，确认 `ok`、`exact_pin_net_match`、`placement_match`、`same_parts` 和 `native_drawing_match` 为 `true`，`missing_nc`、`extra_nc`、`differences` 都为空。`native_drawing_match` 检查落盘的线段覆盖、分支是否真实连通、符号本体及引脚线段是否被穿越、电源标识。每页 `symbol_clearance_match` 为 `true`，`wires_through_symbols` 为空。若只复验，使用同一个计划和 `--out`，加 `--verify-only`，不重新画图。原生调用失败时保留日志，从另一个新目录重跑。`view/index.html` 可离线浏览，`svg-report.json` 单独记录未绘制的图元。

## 验证范围

- 重复规划，同一输入应得到同一 Python 计划。旧图重排或移动不能进入新计划。相异网络交叉、连接被标 NC、找不到实际引脚或器件超出版面时拒绝继续。
- 高密度总线同页绘制时，两个符号上实际一一对应的引脚应彼此相对。只有端点顺序、间距、方向都能对齐、且导线不会碰到符号或其他网络时才拉直线，不能为排线改脚或改网。RK3588 样例四页 DDR 是这种画法。
- 检查同一功能块能否沿实线阅读。MP157 的 STPMIC1 示例应从 U4 直接接到四颗电感，并把 C51 等 5V 输入电容画到同一组并联轨。计划 JSON 中的 `circuits`、`local_wires` 和 `power_flags` 用于比对画法。高密度或跨页网络仍可保留标签，不要求每一条都拉实线。
- MP157 的 USB-A `J2` 与保护器件 `U11` 的 D+、D− 应从两个符号相对的一侧接线，不从 J2 左侧折回穿过本体。不要通过改两个网络的名称、重绑引脚或把元件挪出功能组来规避检查。
- 代码自测运行 `python -m unittest discover -s tests -p test_cli_schematic_layout.py -v`，无需 EDA 客户端。正式可编辑交付还需上面的 CLI 保存及重开验收。
- 图库笔画和图上的电气线要区分。在 RK3588 中，电容的极板与颈线都是符号内的原生 `POLY`，不能写为画布导线的 `LINE`。官方 CLI 调用 `getCurrentRenderedAreaImage`，确认嘉立创实际看到极板、连线以及按回路分组的阻容。

## 一套工程内的多个原理图

`circuit_input.py`、`preview_svg.py` 和 `native.py --verify-only` 接受 `--schematic`，值可为原理图名或 UUID。未指定且存在多套原理图时拒绝猜测。对照图可以用 `--baseline-schematic` 指定不同的原理图名。参考网表必须从目标原理图导出。不同板的文件分别指定输出目录，防止同名的 P01 预览互相覆盖。

```powershell
python scripts/preview_svg.py <工程目录> --schematic Main --out <主板预览目录>
python scripts/native.py <计划.json> --circuit <电路.json> --out <原工程目录> --verify-only --schematic Main --erc --audit-dir <本次检查目录>
```

独立验收时，计划中同一位号的多单元须在同一原理图内。多板共用计划时，图页名称和器件位号应跨板唯一。不同板复用页名或位号时，各提供本板的计划和清单。编辑器准备检查使用整个工程的页数，连接关系只核对本板。不要把 `ok` 直接用于放行制造，另看 `native_erc.passed`。保存后核对 `label_size_match`，发现不同步时查 `wrong_label_sizes`。

## 同页并排的功能块

保留 `groups` 和 `new_page` 分页规则。可在规则根级增加以下字段。每页一个对象，`rows` 中每行按从左到右列出组 ID。每个非空组恰好用一次。可选的 `widths` 和 `top` 使用原理图坐标单位。未启用 `page_rows` 时沿用自动分页。

```json
{
  "page_rows": [
    {"rows":[["input","clamp"],["regulator"]],"widths":{"input":740,"clamp":680}},
    {"rows":[["control"]],"top":25}
  ]
}
```

指定排版仍会复核器件边界、接点和导线。放不下时调整列宽或拆页，不缩小符号或改变接线。

对于网名无法自动识别的电源，可在该组添加 `"supply_nets": ["LOGIC_A", "PANEL_IN"]`。名称必须匹配本组实际网络，不能包含地。仅将尚未归属的、同电源同地的去耦电容并联，使用原生电源和地标记。这个选项不能用来合并两个电源或跨板共享网络。
