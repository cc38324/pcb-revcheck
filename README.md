# pcb-revcheck · PCB 改版验收

离线核对嘉立创 EDA 专业版 PCB 的改版网表和制造约束。比较与制造检查仅使用 Python 标准库，不需要启动 EDA。

## 快速运行

需要 Python 3.11 或更新版本。在仓库根目录即可运行，不用安装第三方模块。

```powershell
python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/after --expect tests/fixtures/revcheck/expected.json
python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/after --json
python -m unittest discover -s tests -v
```

第一条命令应列出 `R1.2` 从 `LED_A` 改到 `LED_PWM`，并输出「验收通过」。第二条省略预期清单，同一变化会被报告为「非预期」。支持工程目录、`.eprj3` 索引路径或直接指定 `.epcb2`。目录有多块 PCB 时用 `--board PCB1` 明确选择。

预期清单是 JSON 数组。每项写 `ref`（位号）、`pad`（焊盘号）、`before`（原网络）、`after`（新网络）。用 `null` 表示这一侧没有分配网络。允许的变化必须与实际结果精确匹配，漏做和多做都会报告。

| 退出码 | 意义 |
| --- | --- |
| 0 | 实际变更符合预期，且所选制造检查通过 |
| 1 | 有非预期变更、漏做变更或制造规则错误 |
| 2 | 输入无效，未进行验收 |

## 制造检查

```powershell
python -m pcb_revcheck dfm path/to/project --rules tests/fixtures/dfm/defaults.toml --json
python -m pcb_revcheck before after --expect expected.json --dfm --json
```

第二条只对新版应用制造规则，网表与制造结果都通过才退出 `0`。不加 `--dfm` 时保留原来的网表验收行为。制造检查同样支持 `--board PCB1`；规则文件可省略，默认值见 [dfm.toml](tests/fixtures/dfm/defaults.toml)。

| 检查项 | 默认行为 |
| --- | --- |
| GND 十字热隔离 | 检查焊盘接触到的同网同层铺铜。直连、不连接、找不到可确认的规则或发散参数无效均报错。没有接触铺铜的焊盘不计入此项覆盖。 |
| DIP / 插件脚与贴片 | 按插件镀孔焊盘铜边到其他贴片器件外廓的最短距离。小于 5 mm 报错，正好 5 mm 通过。默认两面都查，可设 `dip_smd_side = "solder"` 只查焊接面。 |
| 钻孔与焊环 | 区分金属化焊盘孔 PTH、非金属化孔 NPTH 和过孔 VIA，分别检查适用的最小孔径或槽宽、最小焊环。 |
| 板边 | 校验闭合板框，检查钻孔及铜焊盘离外板边和内切口的距离，默认各 0.3 mm。 |

贴片外廓取封装元件外形层与贴片焊盘在器件局部坐标系下的包络，没有外形层时退回焊盘包络。GND 检查只验证已声明的连接方式，不验证客户端重新覆铜后是否实际形成完整热焊辐条。报告涵盖上述规则，不能替代完整 DRC、Gerber 或装配签核。

对已确认需要直连的地焊盘，可在制造规则添加 `[[dfm.ground_exceptions]]`，每条精确写 `ref`、`pad`、`net`、`layer` 和 `reason`。例如 RK3588 背面去耦的地焊盘只绑定指定实例和铜层，同封装其他器件、同一器件其他焊盘或其他铜层仍检查十字热隔离。例外只接受明确直连，目标错误、无同网铺铜或仍为热隔离时会报错。通过的例外和依据会写入报告。

## 复杂芯片建库与规则工厂

使用 `python -m pcb_revcheck factory` 按锁定版本抓取供货库和芯片资料，读出脚表、功能块与机械证据，生成并读回 EasyEDA 专业版草稿库。现有 **RK3588 非 S** 和 **RK806-1** 两份真实配置，前者核对 1088 球和复用记录，后者拆 15 个符号单元并核验 9 窗 EP 钢网草案。

`factory apply-rules` 在副本按位号、焊盘和极性绑定网络，写入原生差分对与规则。阻抗目标、严格长度边界、定点去耦、热工况和 GND 例外随工程保存并由 `factory check-rules` 读取。没有走线或实际工况时可交付草稿，不能报生产通过。复现和参数见 [Rockchip 工厂样例](examples/rockchip-factory/README.md)。

## CAD 查图

```powershell
python -m pip install ".[cad]"
New-Item -ItemType Directory -Force out/cad | Out-Null
python -m pcb_revcheck cad inspect tests/fixtures/cad/mechanical.dxf --svg out/cad/mechanical-preview.svg --json
python -m pcb_revcheck cad inspect drawing.dwg --dwg-converter "C:/tools/libredwg/dwg2dxf.exe"
```

用浏览器打开 SVG，绿色是板边，蓝色是金属化安装孔（PTH），橙色是非金属化安装孔（NPTH）。`--show-all` 同时显示未被选中的几何。DWG 需安装 LibreDWG 的 `dwg2dxf`，可放入 PATH 或显式指定。DXF 不需要转换器。 [LibreDWG 下载](https://github.com/LibreDWG/libredwg/releases)

图层名优先用 `OUTLINE`、`PTH`、`NPTH`，也可用 `--outline-layer`、`--pth-layer`、`--npth-layer` 显式映射，每种参数可重复。`--explicit-layers` 关闭自动匹配。未分类的圆会单独计数，不从孔径推断是否镀铜。没有有效 `$INSUNITS` 的图纸必须用 `--units` 指定单位，例如 `--units mm`。

支持模型空间内平行于 XY 的线、圆、圆弧、2D 折线（含 bulge）、椭圆、样条和本地块参照。板边可由多段拼接，默认接点公差 0.01 mm；曲线转换为折线，圆弧分段偏差目标不超过 0.005 mm。安装孔只接受 `CIRCLE`，其他闭合形状可作为内切口。选中层存在不支持的几何时会报错并可查看图层清单；只查图不会改写输入。

### 导入板边与安装孔

```powershell
python -m pcb_revcheck cad import tests/fixtures/cad/mechanical.dxf path/to/project --replace-outline -o out/mechanical-check
python -m pcb_revcheck dfm out/mechanical-check --rules tests/fixtures/dfm/defaults.toml
```

打开输出目录中保留原名称的 `.eprj3` 索引即可查看副本。也可用 `-o out/mechanical-check.epcb2` 只生成 PCB 文件。已有板边时需要 `--replace-outline`；只导入安装孔时保留原板边。原工程和图纸不改写，输出必须是新路径且不放在输入工程里。

- 一个外板框和内部切口写入板边层。不能导入未闭合、自交或相接的轮廓及多个外板框。
- 金属化与非金属化安装孔分别写成 `plated: true` 和 `plated: false` 的多层钻孔焊盘。PTH 默认单边铜焊环 0.3 mm，可用 `--pth-annular-mm` 调整，默认不接网。NPTH 不加铜焊环。
- 相同孔位、孔径和金属化的现有圆孔会复用。冲突、穿边或重叠时停止。CAD 坐标默认与 PCB 的 Y 向上一致，可先 `--rotate-deg` 再 `--offset-mm X Y` 对齐，并用相同参数预览。
- 修改机械几何会清理已有铺铜填充缓存，但保留铺铜定义。打开副本后重建覆铜并运行完整 DRC，尤其核对新增孔对走线和铜面的影响。

## 文件格式与范围

- 按位号和焊盘号对比逻辑网络分配。不同版本的内部记录 ID 可以不同。
- 支持嘉立创/EasyEDA 专业版文件夹工程、`.epcb2` 内嵌封装和复合 ID。按文档及归一化 ID 归并记录，较大 ticket 优先，同票时按 V3 取较大的 client。比较和 DFM 都不修改输入。
- 不检查物理断线、短路、阻抗或完整生产资料。不支持旧格式、自动布线和完整画板。原改版示例是自造的最小网表样例，不是可打样项目，也不包含制造检查需要的封装。
- 绘图方向和截图方案见 [技术选型](docs/architecture.md)，可运行验收项见 [目标验收表](docs/acceptance.md)。

格式与检查参考 [EasyEDA Format Skill](https://github.com/easyeda/easyeda-format-skill)、[EasyEDA EPRJ3 Skill](https://github.com/easyeda/easyeda-eprj3-skill)、[嘉立创专业版设计规则](https://prodocs.lceda.cn/cn/pcb/design-design-rule/) 和本地 EasyEdaTool 的 `eprj3.rs`、`dfm.rs`。

## 正式样例

- [RK3588](examples/rockchip-factory/README.md) 包含 RK3588 和配套电源芯片的建库与规则验证。
- [STM32MP157](examples/stm32mp157/README.md) 包含可打开的八页原理图、已核对网表和重画命令。

每次运行生成的工程、预览和报告放在 `out/`。基础功能的测试数据放在 `tests/fixtures/`。

## 封装与原理图技能

[`easyeda-hardware-design`](skills/easyeda-hardware-design/SKILL.md) 是可独立使用的 Codex 技能。它用 EasyEdaTool 拉立创草稿库或画封装，用厂商 PDF 和顶底图复核焊盘，并从参考网表、PDF 或位图重建按功能分块的可编辑原理图。生成时把比赛文字、参赛人和实际项目名写在每页右下角。参考图不可读的连接先记为待确认，不作为已知网络。详见 [可运行的 555 样例](skills/easyeda-hardware-design/references/easyeda-delivery.md)。

[`easyeda-cli-schematic`](skills/easyeda-cli-schematic/SKILL.md) 是独立的原理图排版技能。它用已核对的网表和符号库重新计算功能分组、分页和走线，用嘉立创 EDA CLI 画线并保存可编辑工程。Python 从落盘工程生成离线 SVG。无需旧布局 TOML，也不依赖 EasyEdaTool 执行文件。详见 [从网表绘制与验收](skills/easyeda-cli-schematic/references/from-netlist.md)。

#嘉立创EDA AI生态热身赛
