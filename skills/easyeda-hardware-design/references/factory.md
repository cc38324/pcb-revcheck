# 复杂芯片资料与规则工厂

仓库 pcb-revcheck 的 factory 子命令负责证据、库和规则落盘，EasyEdaTool 负责原生文档写入。当前 Windows 工作区在 E:\project\pcb-revcheck。换机器时定位该仓库和 EasyEdaTool，而不是依赖上一次任务的 out 目录。仓库根 examples/rockchip-factory/README.md 有可复跑的命令，安装可选依赖使用 python -m pip install -e ".[factory]"。

## 抓取并核对

1. 先锁定厂家、完整 MPN、封装后缀、手册版本、URL 与原文件散列。RK3588 和 RK3588S 不可混用。RK806-1 对应嘉立创 C5156483，不用 -2 或 -3 替代。
2. 用 factory fetch 抓锁定资料和供货库草稿。用 factory build 逐脚输出证据及原生库。PDF 跨页表按字形基线归行，保留每条出处。BGA 核对完整球号集合、空位、A1 和顶底转换。染色标记不是球，用实心/空心轮廓区分。球径、端子尺寸和目录铜盘尺寸分别保存。
3. 先按功能拆可读符号单元，再把符号脚号与物理 PAD 一一比对。RK3588 把复用组、PinOut 的 Function Number 和真实 IOC 配置值分开。对 MCU/FPGA/PMIC 的未用脚、供电域、模式互斥、开漏或 NC 有分歧时保留冲突，不能当已确认；不可根据参考电路外观自动赋网络。
4. 带散热 EP 的 QFN 钢网用独立图形分窗，铜盘及有效周边脚号保持不变。确认关闭底层/顶层 EP 自动开窗的相应覆盖，不让大窗填掉窗桥。计算面积比、覆盖率、窗桥、边缘余量、已声明过孔避让并回读导出的钢网层。没有实际贴片厂箔厚、窗桥及工艺验收时标草稿。RK806 验证了 68 脚加 EP 69、15 个单元以及 9 个钢网开口，不代表其 OTP 与供电电路已复原。

## 工程规则

- 样例 board-rules.json 是按目标PCB绑定的计划。先从工程读真实位号、焊盘、网名、差分极性与叠层，再用 factory apply-rules 写到新工程目录。原生差分规则存于 .eprj3 所索引的 PCB 文档。原生选择器及参数必须读回，原理图和网络要保持不变。
- 工程旁的 factory-native-constraints.toml、factory-external-checks.toml 和 factory-dfm.toml 用于检查还原。阻抗目标、严格小于的边界、去耦铜路径及热工况不是原生几何规则。运行 factory check-rules 查实际走线和缺失证据，不能以命令成功写入代替物理通过。没有厂商定义的距离阈值，就按确知的布置条件检查并明确记录未给该数值。
- GND 默认十字热隔离。若资料对某焊盘推荐实连，可通过 [[dfm.ground_exceptions]] 精确匹配 ref、pad、net、layer 并保留 reason。只接受有效的同网铺铜直连。例外不用通配，不扩展到同封装的其他器件或同网的其他焊盘，亦不取消焊接热平衡检查。Rockchip 指南 V1.3 §4.3.2 给的是 RK3588 背面去耦地焊盘的具体建议。
- 写出工程前明确当前是库草稿、规则测试夹具还是实板。放行时根据实际需求核实原理图/ERC、PCB/DRC、工艺、回流、阻抗和热证据。没布线、没目标叠层或缺工况时不凭试片报告放行。输出图纸继续套用[生成、图签和验收](easyeda-delivery.md)的原生比赛图签。

## 快速验收

供应商库不当作金样。确认 RK3588 的 1088 球且镜像负例失败，RK806 的原生 69 脚和钢网 Gerber 裸焊盘 9 窗。工程报告应显示 RK3588 的 USB2 极性绑定、指定 GND 直连命中记录、以及未布线时的阻抗不确定。对实际已有走线的工程，额外造一条线宽/间距合格但阻抗超出的样件，验证外部目标阻抗能拦住。

参考 [RK3588 资料 Rev 2.2](https://rockchip.fr/RK3588%20datasheet%20V2.2.pdf)、[RK806 资料 Rev 1.4](https://rockchip.fr/RK806%20datasheet%20V1.4.pdf) 和 [IPC 标准版本表](https://www.electronics.org/ipc-document-revision-table)。
