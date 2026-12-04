# CM3588 载板库来源

- [CM3588 官方硬件资料](https://wiki.friendlyelec.com/wiki/index.php/CM3588) 指定 4 个 DF40C-100DP 模组插头及载板对应的 DF40HC(3.0)-100DS-0.4V(51)。选择完整 RK3588 非 S。机电定位使用实物和厂家尺寸图，不用原理图推断。
- [CM3588 Pinout and Interfaces PDF](https://wiki.friendlyelec.com/wiki/images/3/37/CM3588_Pinout_Interfaces.pdf) 的物理编号和信号名存于 [cm3588-connectors.tsv](cm3588-connectors.tsv)，第 2–7 页。第 11 页 CAN 复用用于 CON3.66/68 的接口选择。增加的载板网名和连接在设计脚本里明确定义。
- [CM3588 NAS SDK 2309 原理图](https://wiki.friendlyelec.com/wiki/images/1/15/CM3588_NAS_SDK_2309_SCH.PDF) 的第 2、3、6、11、12、17 页用于逐脚交叉核对。HDMI 只取 TMDS、DDC、HPD 与电源。DSI30 针参考 CON7，没把原图整个工程复制进样例。
- [CM3588 核心板 2309 原理图](https://wiki.friendlyelec.com/wiki/images/0/00/CM3588_2309_SCH.PDF) 用于确认模组内已有电源、DDR、存储和 HDMI 耦合。原件不放仓库。

| 资料 | SHA-256 |
| --- | --- |
| CM3588 Pinout PDF | `a7de8e3a5cdb048c0096a4ba7a428797b2af043c7b357666de26da323a3920bc` |
| CM3588 NAS SDK PDF | `e022b14c9bc252dfc19674c878213c648d97a9447cd5aebb16b4040461e8d6e4` |
| CM3588 Core 2309 PDF | `a32b69eed91f13a98e1c33b3ba4467ae4b2282b6a8d9fe28fde8bc493e6ac568` |

有原件时可执行 `python examples/rockchip-factory/scripts/cm3588_pinout.py <PDF>` 复算表格。脚本只接受锁定哈希，按编号列和实际文字坐标提取，不在相邻行推断相似网。

## 载板器件

[TI TPS54302](https://www.ti.com/lit/ds/symlink/tps54302.pdf) 的 5 V 参考应用作 SW、BOOT、L 与 FB 网络依据，EN 改为受模组 PMIC 控制。[TI TPS2553](https://www.ti.com/lit/ds/symlink/tps2553.pdf) 采用 DBV 六脚版，按 HDMI、DSI、USB 负载分别限流。[TI TLV755P](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 为 3.3 V 外设电源。[TMDS ESD](https://www.ti.com/lit/ds/symlink/tpd4e05u06.pdf)、[USB ESD](https://www.ti.com/lit/ds/symlink/tpd2eusb30.pdf) 和 [SN65HVD230](https://www.ti.com/lit/ds/symlink/sn65hvd230.pdf) 依据各自封装针脚。相同器件若换后缀，要再核对脚序和实际封装。

符号通过 [原生符号脚本](../../scripts/car_display_library.py) 构建并嵌入图页，库内容可追溯。四个模组连接器分单元显示、保留实际物理编号。PCB 封装尚未由厂图核准，不含猜测的 land pattern。
