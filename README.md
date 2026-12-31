# pcb-revcheck · PCB 改版验收

离线核对嘉立创 EDA 专业版 PCB 的改版网表和制造约束。比较与制造检查仅使用 Python 标准库，不需要启动 EDA。已有工程可增量修改原生器件和铜，按料号拉取供应商 STEP，并从保存的板框、孔位和上下板面生成装配模型。[增量改板与三维装配 Skill](skills/easyeda-pcb-assembly/SKILL.md)

## 导出 Altium Designer 工程

在本仓库根目录使用 [export_ad.py](export_ad.py)。也可用 `python -m pcb_revcheck export-ad` 调用同一入口。传入原工程 Git 根目录或唯一的 `.eprj3` 索引。先保存并关闭对应的嘉立创编辑窗口，脚本用官方 `lceda-pro` 离线导出，保留其他已打开的会话。

```powershell
python export_ad.py E:/project/ESP32Projects/BenchScope --check
python export_ad.py E:/project/ESP32Projects/BenchScope
python export_ad.py E:/project/Controller-Rev2 --raw
```

- 在本机 `pcb-revcheck` 根目录也可直接运行 `python export_ad.py`，默认查找相邻的 `ESP32Projects/BenchScope`。在原工程中运行时优先使用当前工程。默认写入工程的 `out/`，重复导出自动加序号，`--out` 可另选目录。
- [BenchScope 双板校正](pcb_revcheck/benchscope_ad.py)依赖 Shapely 2.1 及以上（可用 `python -m pip install -e ".[altium]"`）和带 Altium 网表功能的 EasyEdaTool。可用环境变量 `EASYEDATOOL` 指定其可执行文件。校验工程内的最新读回、焊盘网络、内层实铜、板框和局部网名，保留现有走线及飞线。打开 `BenchScope.DsnWrk` 或分别打开 Main、Base 的 `.PrjPcb`。层叠假设与已知差异见压缩包中的 README 和 Review 目录。
- 其他原工程使用 `--raw` 获取官方 `*-AD-original.zip`，仅核对压缩包与 PCB 文档，不套用 BenchScope 的叠层和器件规则。原始导出可能丢失局部网络或异形焊盘信息。各版本均须在 AD 内编译并复核规则后使用。

## 嘉立创多工程工厂

使用 [easyeda-project-factory](skills/easyeda-project-factory/SKILL.md) 在嘉立创 EDA 专业版原工程中管理派生开发。新建工程时立刻初始化独立 Git 并提交基线。编辑、按功能复用、机械导入和改版在原目录主分支完成，不创建工程镜像、任务分支或额外 worktree。

```powershell
$factory = "skills/easyeda-project-factory/scripts/eda_factory.py"
python $factory project-init E:/project/Controller-Rev2 --name "控制器二代"
python $factory project-status E:/project/Controller-Rev2
python $factory project-review E:/project/Controller-Rev2 --base HEAD
```

`project-init` 在最终目录先建立独立 Git，再建立需求、验收、库、原生硬件与输出目录，并通过嘉立创官方 CLI 核对原理图和 PCB 后提交。历史比对直接读 Git 对象，不签出基线。正式制造资料用 `project-release` 清掉旧包再导出，Gerber、BOM 和贴片坐标以完整 Git hash 命名。[原工程工作流](skills/easyeda-project-factory/references/assembly.md) · [制造资料打包](skills/easyeda-project-factory/references/release.md)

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

## 焊盘距离与器件布局

`placement` 只读检查已保存的 PCB。可用它给去耦、反馈或时钟电路设置项目自己的同网焊盘中心距上限。将下列数组保存为 `pairs.json`，按实际位号和脚号替换示例。

```json
[
  {"source":"C1.1", "target":"U1.3", "max_mm":3.0}
]
```

```powershell
python -m pcb_revcheck placement path/to/project --board PCB1 --rules pairs.json --json
```

脚本按内嵌封装和实例的旋转、镜像读取铜焊盘中心，单位为毫米。退出码 `0` 表示全部通过，`1` 表示超距，`2` 表示输入有误。空清单、重号焊盘、空网络、缺失引脚和跨网配对都会报错。中心距用来评估器件相对位置，实际线长、回流、阻抗及可制造性需要另行检查。

工程的布局生成器可以调用 [place_near](pcb_revcheck/placement.py)。把每个移动焊盘的封装内偏移和目标坐标配为 `Target`，传入含余量的半宽、半高及 `legal(bounds)` 回调。回调按板框、禁布区和已摆器件判定能否放下旋转后的外接矩形。算法按用户指定的网格和搜索半径最小化加权距离平方和，返回坐标、角度、板面和外接框。底面先镜像局部 Y 再旋转。无解会报错，调用方决定是否改约束，库本身不会写回工程。

## 双面试布线

[grid_router.rs](pcb_revcheck/grid_router.rs) 是可选的网格寻路器。它处理已有布局上的点对连接，读取二进制网格，从标准输出返回带层号的折线。不会打开、修改或上传工程。用 Rust 2021 编译，既有 Python 检查命令无需安装 Rust。

```powershell
rustc --edition 2021 -O pcb_revcheck/grid_router.rs -o out/grid-router.exe
rustc --edition 2021 --test pcb_revcheck/grid_router.rs -o out/grid-test.exe
.\out\grid-test.exe
```

- 网格间距 0.10 mm，动态线宽和最小间隙均按 0.18 mm，过孔外径 0.60 mm。调用端将焊盘、板边、禁布、已布线等按走线和过孔两种包络分别扩张。孔径、叠层、差分阻抗与载流能力由工程另核。
- 输入为小端序。先写四个 `u32` 值，依次为宽、高、最多迭代次数和连接数。再逐条写六个 `u32` 值，依次为网络号、起点、终点、起点层掩码、终点层掩码、优先级。点号为 `y * 宽 + x`，层掩码 1、2 或 3，优先级大于 0 时首轮优先且换层成本较高。
- 随后连续写两层走线矩阵，每层宽乘高个 `u16`。0 表示可用，1 至 65534 只供对应网络，65535 禁用。四边至少 10 格禁用。最后写一层等大的 `u8` 过孔禁用矩阵，非零即禁用。
- 每条连接输出一行，以从 1 开始的序号开头，后接十进制折点编号。第二层在点号上加宽乘高。同位置换层需要过孔，同网同位置复用过孔。只有序号表示该连接未解，调用方应停止写板。
- 仅处理离散网格。写入前后都要从真实铜面检查间隙、焊盘连通、悬空过孔、板边、安装孔和机械禁布，最后在原生编辑器核对飞线和 DRC。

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

## 物理铜连通与高速电源网检查

`copper` 只读解析多层焊盘、线段、圆弧、过孔和铺铜几何，不依赖 EDA 客户端即可离线核对物理铜连通性、异网间距、丝印压焊盘、源同步高速差分总线和电源去耦回路。

```powershell
python -m pcb_revcheck copper path/to/project --board Main --rules copper.toml --json
```

省略 `--rules` 时按默认线宽（0.127 mm）与异网间距（0.15 mm）检查整板未连通飞线、孤立铜段和单层悬空过孔。项目规则文件只含 `[copper]` 表：

| 规则段 | 核查内容 |
| --- | --- |
| `[copper]` | `min_clearance_mm` 异网铜间距、`min_track_width_mm` 最小线宽、`min_silk_pad_mm` 丝印到焊盘铜边间距（识别原生 `layerIdReplacements` 图层重映射）、孤立铜与悬空过孔。 |
| `[[copper.diff_pairs]]` | 差分两腿连通性、对内长度差 `max_skew_mm`、过孔和走线层对称性、接收端跨接终端距 `max_termination_mm`、相邻层参考地覆盖率 `min_ground_coverage`（及跨内层 `min_any_ground_coverage`）、换层过孔到最近回流地孔/地脚距离 `max_return_via_mm`。 |
| `[[copper.buses]]` | 按 `group` 归组源同步总线（如 ADC LVDS 数据对相对 `DCO` 随路时钟），检查组间长度差 `max_skew_mm`。 |
| `[[copper.rails]]` | 电源网全连通或关键 `endpoints` 同岛连通、最窄线宽 `min_width_mm`，以及低于 `target_width_mm` 的细颈累计长度 `max_narrow_mm`。 |
| `[[copper.decoupling]]` | 指定芯片各电源脚到同一连通铜岛上最近去耦电容焊盘的距离 `max_power_mm`，以及电容地端回到芯片地脚的距离 `max_return_mm`。 |

几何线长与相邻参考地覆盖率用于及早暴露缺参考平面、跨层无回流孔、终端过远与电源细颈，不能替代含真实叠层介质和芯片 IBIS 模型的场求解阻抗与时序签核。

## 复杂芯片建库与规则工厂

用工厂 Skill 的 `datasheet fetch` 和 `datasheet audit` 核对锁定版本的脚表、功能块与机械证据。现有 **RK3588 非 S** 和 **RK806-1** 两份真实配置，前者用于核对 1088 球及复用记录，后者包含 15 个功能单元及 9 窗 EP 钢网草稿参数。

用目标工程中的实际位号、焊盘和极性绑定原生和外部规则。没有实际走线、叠层或工况时不能报生产通过。资料版本与参数见 [Rockchip 工厂样例](examples/rockchip-factory/README.md)。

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
python -m pcb_revcheck cad import tests/fixtures/cad/mechanical.dxf path/to/project --in-place
python -m pcb_revcheck dfm path/to/project --rules tests/fixtures/dfm/defaults.toml
```

原位导入须使用已纳入 Git 的原工程主分支，只修改目标 PCB 和索引。图纸原件不改动。已有板边且要替换时加 `--replace-outline`。只导入安装孔时保留原板边。核对 `git diff` 后再提交。

- 一个外板框和内部切口写入板边层。不能导入未闭合、自交或相接的轮廓及多个外板框。
- 金属化与非金属化安装孔分别写成 `plated: true` 和 `plated: false` 的多层钻孔焊盘。PTH 默认单边铜焊环 0.3 mm，可用 `--pth-annular-mm` 调整，默认不接网。NPTH 不加铜焊环。
- 相同孔位、孔径和金属化的现有圆孔会复用。冲突、穿边或重叠时停止。CAD 坐标默认与 PCB 的 Y 向上一致，可先 `--rotate-deg` 再 `--offset-mm X Y` 对齐，并用相同参数预览。
- 修改机械几何会清理已有铺铜填充缓存，但保留铺铜定义。在原工程重建覆铜并运行完整 DRC，尤其核对新增孔对走线和铜面的影响。

## 文件格式与范围

- 按位号和焊盘号对比逻辑网络分配。不同版本的内部记录 ID 可以不同。
- 支持嘉立创/EasyEDA 专业版文件夹工程、`.epcb2` 内嵌封装和复合 ID。按文档及归一化 ID 归并记录，较大 ticket 优先，同票时按 V3 取较大的 client。比较和 DFM 都不修改输入。
- `compare` 和 `project-review` 对比焊盘网表变化；物理断线、异网铜间距、参考地回流与去耦细颈用 `copper` 检查，仍不替代完整生产资料与场求解阻抗签核。原改版示例是用于验证网表差异的最小样例，不是可打样项目。
- 绘图方向和截图方案见 [技术选型](docs/architecture.md)，可运行验收项见 [目标验收表](docs/acceptance.md)。

格式与检查参考 [嘉立创格式 Skill](https://github.com/easyeda/easyeda-format-skill)、[嘉立创工程 Skill](https://github.com/easyeda/easyeda-eprj3-skill) 和 [嘉立创专业版设计规则](https://prodocs.lceda.cn/cn/pcb/design-design-rule/)。

## 正式样例

- [RK3588](examples/rockchip-factory/README.md) 是裸 RK3588 显示主板，含 RK806-1 电源、板载 DDR、eMMC、Wi-Fi／蓝牙、USB 与显示原理图，另有建库与规则验证。
- [STM32MP157](examples/stm32mp157/README.md) 包含可打开的八页原理图、已核对网表和重画命令。

两个样例各有 `spec/`、`library/`、`hardware/` 和 `out/`。样例源文件随 Skill 一起提交，不另建 Git。每次运行生成的工程、预览和报告留在样例的 `out/`，不会进 Git。基础功能的测试数据放在 `tests/fixtures/`。

## 封装与原理图技能

[`easyeda-hardware-design`](skills/easyeda-hardware-design/SKILL.md) 汇总器件取证、封装和原理图复核方法。参考图不可读的连接先记为待确认，不作为已知网络。详见 [原理图和比赛图签](skills/easyeda-hardware-design/references/easyeda-delivery.md)。

[`easyeda-cli-schematic`](skills/easyeda-cli-schematic/SKILL.md) 是独立的原理图排版技能。它用已核对的网表和符号库计算功能分组、分页和走线，通过嘉立创官方 CLI 画线和保存，Python 从落盘文件生成离线 SVG。详见 [从网表绘制与验收](skills/easyeda-cli-schematic/references/from-netlist.md)。

#嘉立创EDA AI生态热身赛
