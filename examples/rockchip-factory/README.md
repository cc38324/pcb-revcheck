# RK3588 车机屏幕开发板与 Rockchip 器件证据

从 [嘉立创原生原理图](hardware/RK3588-CarDisplay/RK3588-CarDisplay.eprj3) 打开车机屏幕开发板。载板使用友善电子 CM3588 2309，复用完整 RK3588 模组内部的内存、电源和启动存储，在载板上实现 HDMI、MIPI DSI、USB 触控、12 V 台架输入及车辆接口实验电路。这里交付原理图，不是已布线、上车或量产的 PCB。[需求](spec/car-display/requirements.md) · [验收](spec/car-display/acceptance.md) · [模组与外设来源](library/car-display/README.md)

同目录另保留 **RK3588 非 S** 和 **RK806-1** 的芯片级证据与规则试板输入。这不等同于车机载板的芯片版设计。上游 PDF、XLSX 和供货库文件不进入 Git。

- `spec/` 放 [需求说明](spec/requirements.md)、[验收口径](spec/acceptance.md) 和 [板级验证规则](spec/board-rules.json)。
- `library/` 放 [器件资料配置](library/profiles/)，以及 [符号](library/symbols/README.md) 和 [封装](library/footprints/README.md) 来源说明。
- `hardware/` 放 [原生工程和试板设计输入](hardware/README.md)，`scripts/` 放设计和复核脚本，验收、日志和预览只写 `out/`。样例不独立建 Git，原生工程随 Skill 一起提交。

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
