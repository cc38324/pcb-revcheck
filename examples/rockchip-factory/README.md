# RK3588 芯片级显示主板与 Rockchip 器件证据

主样例是一块裸 RK3588 显示主板。RK3588 非 S、两颗 LPDDR4X、eMMC 和 PCIe Wi-Fi／蓝牙射频模块都在同一块主板上。原理图也包含 RK806-1 电源、启动和调试、USB 2.0 和 USB 3.x Type-A、USB Type-C OTG、HDMI、四通道 MIPI DSI、触控及千兆以太网。

[打开嘉立创专业版工程](hardware/RK3588-DisplayBoard/RK3588-DisplayBoard.eprj3) · [整板需求](spec/chipboard/requirements.md) · [验收与图页](spec/chipboard/acceptance.md) · [器件与参考来源](library/chipboard/README.md)

本样例交付可编辑整板**原理图**，没有完成 PCB 布局布线或实物启动验证。原 CM3588 载板保留对照，不作为整板样例。上游资料文件不进入本仓库。

## 复核整板

在仓库根执行。归档样例不单独建 Git。Python 从逐脚证据计算布局，不继承参考图页坐标。绘制与原生网表读回用嘉立创 CLI。SVG 直接从已保存的项目渲染，不依赖 EDA 界面。

```powershell
$sample = 'examples/rockchip-factory'
python "$sample/scripts/chipboard.py" prepare --run board-layout-check
python "$sample/scripts/chipboard.py" verify --run board-native-check
python skills/easyeda-cli-schematic/scripts/preview_svg.py "$sample/hardware/RK3588-DisplayBoard" --out "$sample/out/board-preview"
```

打开 `out/board-preview/index.html` 查看分页图集。已提交的硬件工程只读回，不复制或覆盖。首次创建用 `draw`，若客户端关闭导致首次创建中断，可用 `resume --run <新的运行名>`，它核对原始符号和已画页，只继续还没有导线和图框的页面。

P05 的修订是原生 CLI 原位操作。脚本计算各回路里的相对位置，然后用 `sch_PrimitiveComponent.modify` 重摆已有器件，用 `sch_PrimitiveWire.create` 画线，并用官方 CLI 保存、截图和重开验收。符号库改用嘉立创原生折线绘制极板，不改变引脚。首次创建的旧流程写入了器件骨架，因此不把整个历史工程称为从空白用 CLI 实例化。

## 器件证据与规则试板

同目录另保留 **RK3588 非 S** 和 **RK806-1** 的规则试板输入。它和上面的整板不共用位号，不能互套连接或制造规则。

- `spec/` 放 [需求说明](spec/requirements.md)、[验收口径](spec/acceptance.md) 和 [板级验证规则](spec/board-rules.json)。
- `library/` 放 [器件资料配置](library/profiles/)，以及 [符号](library/symbols/README.md) 和 [封装](library/footprints/README.md) 来源说明。
- `hardware/` 放 [原生工程和试板设计输入](hardware/README.md)，`scripts/` 放设计和复核脚本，生成报告、日志和预览只写 `out/`。样例不独立建 Git，原生工程随 Skill 一起提交。

- RK3588 对照 Rev 2.2、Rev 1.9、底视图和 Rockchip PinOut。区分复用组、手册 Function Number 和实际 IOC 寄存器值，不从名称猜寄存器。
- RK806-1 对照 Rev 1.4/1.2，核查 EP 接地、10 个 Buck、PLDO、NLDO、SPI/I²C 和时序。15 个符号单元是设计分组，不能视为参考板已逐脚移植。
- RK806-1 机械 ePAD 名义值 5.49 mm，5.50 mm 是目录草稿铜盘。试验 3×3 方窗，1.36 mm 边长，0.32 mm 窗桥、约 55% 覆盖。确认原生库 EP 的自动开窗与独立钢网窗不会重叠，再以 Gerber 回读，工艺尺寸以目标装配为准。

## 核对证据

在仓库根执行，已有资料可直接指向锁定目录。 `datasheet audit` 读取实际文件并核对脚号、功能和机械证据，自身不写入设计。

```powershell
python -m pip install -e ".[factory]"
$factory = "skills/easyeda-project-factory/scripts/eda_factory.py"
$sample = 'examples/rockchip-factory'
$run = "$sample/out/evidence"
python $factory datasheet fetch "$sample/library/profiles/rk3588.json" --sources "$run/sources"
python $factory datasheet fetch "$sample/library/profiles/rk806-1.json" --sources "$run/sources"
python $factory datasheet audit "$sample/library/profiles/rk3588.json" --sources "$run/sources" --out "$run/rk3588-evidence.json"
python $factory datasheet audit "$sample/library/profiles/rk806-1.json" --sources "$run/sources" --out "$run/rk806-evidence.json"
```

`spec/board-rules.json` 用于记录待验证的实际端点和资料出处。按目标工程的真实位号、脚号和叠层确认，不能将 U1、C1 等直接用在另一板。正式目标工程的原位修改和 Git 基线见 [工程操作](../../skills/easyeda-project-factory/references/assembly.md)。

严格小于 20 mil 的长度差需检查实布线路径，不能只看字段值。差分阻抗需要参考平面、叠层与板厂验证。去耦和热要求绑定目标器件和工况，没有可核对的数值时不猜。GND 直连例外只绑定目标焊盘及铜层，不影响其它 GND 焊盘。

## 核心来源

- [RK3588 数据手册 Rev 2.2](https://rockchip.fr/RK3588%20datasheet%20V2.2.pdf) pp.21–30、37。
- [RK806 数据手册 Rev 1.4](https://rockchip.fr/RK806%20datasheet%20V1.4.pdf) pp.13–16。
- [嘉立创 C5156483 RK806-1](https://jlcpcb.com/partdetail/ROCKCHIP-RK8061/C5156483)。
- [Radxa ROCK 5B 原理图 V2.20](https://dl.radxa.com/rock5/5b/docs/hw/radxa_rock_5b_schematic_v2.20.pdf) pp.14、22。
