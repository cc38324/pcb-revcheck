# Rockchip 建库与规则工厂实样

两个芯片的可编辑验证工程，非最小系统、非量产电路。保留原始资料的版本和 SHA-256，不把外部厂商 PDF、XLSX 或供货库提交到仓库。

- RK3588 非 S，嘉立创 C5156490。Rev 2.2 / 1.9 两份 PDF、底视图的封闭红环、Rockchip PinOut 以及供货库交叉检查。把引脚的复用组、原表 Function Number 和可能的真实 IOC 寄存器值分开，不从后缀生成驱动代码。
- RK806-1，嘉立创 C5156483。Rev 1.4 / 1.2 两版脚号、名称和方向一致，EP 为接地焊盘 69，库里写 PAD 是标签差别。10 个 Buck、PLDO（含 VCCIO）、NLDO、SPI/I²C、同步/时序及系统电源/地分 15 个单元。功能组织参考 Radxa ROCK 5B 第 22 页，不把 PDF 里的应用电路当成已逐脚复原的网表。
- RK806-1 的封装机械名义 ePAD 边长 5.49 mm，铜盘采用目录草稿 5.50 mm。只替换中央层 7 整窗，保留 68 个周边开口和全部铜盘。关闭 EP 焊盘的自动开窗，以免把分窗重新填满。1.36 mm 的 3×3 方窗覆盖约 55.03%，窗桥 0.32 mm，试验箔厚 0.10 mm、单窗面积比 3.40。这不是装配工艺定版。
- 某些引脚仍未连接，PCB 也未布线。预览工程保留器件原型与局部测试网络，并填上比赛图签。不根据参考图默认复制整套调压、启动和 OTP 设置。

## 重现（PowerShell）

在仓库根执行。安装可选依赖并从 PATH 或显式变量找到 EasyEdaTool。

    python -m pip install -e ".[factory]"
    $env:EASYEDATOOL = "E:\project\EasyEdaTool\target\release\easyedatool.exe"
    $run = "out/rockchip-factory-run"
    python -m pcb_revcheck factory fetch examples/rockchip-factory/rk3588.json "$run/sources" --catalog "$run/catalog"
    python -m pcb_revcheck factory fetch examples/rockchip-factory/rk806-1.json "$run/sources" --catalog "$run/catalog"
    python -m pcb_revcheck factory build examples/rockchip-factory/rk3588.json --sources "$run/sources" --catalog "$run/catalog" --out "$run/rk3588"
    python -m pcb_revcheck factory build examples/rockchip-factory/rk806-1.json --sources "$run/sources" --catalog "$run/catalog" --out "$run/rk806-1"
    python examples/rockchip-factory/run_demo.py --rk3588 "$run/rk3588" --rk806 "$run/rk806-1" --out "$run/project"
    python examples/rockchip-factory/verify_rk806_stencil.py "$run/rk806-1" --out "$run/stencil-audit.json"
    python -m pcb_revcheck factory check-rules "$run/project"

输出库都标记为草稿。构建命令返回 0 表示完成资料和原生记录核对，不是生产放行。最后一个命令对样例会退出 1，原因是差分尚未布线、去耦未完成实际铜路径、缺整机热工况。Gerber 检查使用独立试片，不交付试片的制造文件。

## 给现有工程绑定

    python -m pcb_revcheck factory apply-rules path/to/input-project --plan path/to/plan.json --out out/with-rules
    python -m pcb_revcheck factory check-rules out/with-rules
    python -m pcb_revcheck dfm out/with-rules --rules out/with-rules/factory-dfm.toml

复制并编辑副本，不直接写输入。参考同目录的 board-rules.json，按目标工程的位号、引脚、网络、叠层与实际间距改绑定，不能把 U1、C1 等照搬到另一板。现版只对直线走线校验总长度，遇到差分圆弧或特殊铜形标为未核验。

| 文件 | 内容 |
| --- | --- |
| factory-plan.json | 锁定应用范围和资料、精确的网络端点、需执行的阈值或未闭合条件 |
| factory-native-constraints.toml | 转给 EasyEdaTool 的逐层差分对配置；写入 .eprj3 所索引的 PCB 文档后重新读回 |
| factory-external-checks.toml | 绑定具体芯片电源脚、电容和地返回，热模型只在有实际输入时生成 |
| factory-dfm.toml | 用具体位号、焊盘、网络和铜层声明 GND 直连例外，其他 GND 保持默认十字热隔离 |
| factory-rule-audit.json | 区分写回成功、选定检查通过和生产不放行；保留原生与外部检查结果 |

原生长度差写为 0.508 mm 限值，外部按 Rockchip 小于 20 mil 的开区间校验。差分阻抗需要真实参考平面、叠层和板厂测量，不能换成线宽/间距就宣称电气合格。去耦没有资料给的通用数字时保留条件，也不把工具默认数字冒充厂方约束。GND 例外只验证声明和同网铺铜范围，仍须完成实际覆铜、焊端热平衡和制造复核。

## 核心来源

- [RK3588 数据手册 Rev 2.2](https://rockchip.fr/RK3588%20datasheet%20V2.2.pdf) pp.21–30 和 p.37。
- [RK806 数据手册 Rev 1.4](https://rockchip.fr/RK806%20datasheet%20V1.4.pdf) pp.13–16。
- [嘉立创 C5156483 RK806-1](https://jlcpcb.com/partdetail/ROCKCHIP-RK8061/C5156483)。
- [Radxa ROCK 5B 原理图 V2.20](https://dl.radxa.com/rock5/5b/docs/hw/radxa_rock_5b_schematic_v2.20.pdf) pp.14、22。
