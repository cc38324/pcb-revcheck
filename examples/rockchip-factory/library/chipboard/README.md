# RK3588 裸芯片主板的电气来源

取自瑞芯微 RK3588 AIoT V1.0 参考设计所选功能，图页按本项目重新编排。只在本仓库保留器件位号、封装提示、脚号、脚名、安装标志和网络，不带参考图纸位置，也不把原厂 PDF、DSN、源器件库或中间转换工程发布到仓库。上游资料有原厂标记，不能据下载链接推断它们采用本仓库的开源许可。

| 来源 | 锁定内容 |
| --- | --- |
| [RK3588 AIoT 原生设计 V1.0](https://dl.xkwy2018.com/downloads/RK3588/01_Official%20Release/03_Product%20Line%20Branch_AIoT/03_Reference%20Design/01_RK3588_AIoT_REF_SCH/RK3588_AIOT_REF_SCH_V10_20211228.DSN) | `beddf1a76a9265840500b31f046dc11c9dd6a938ab118acf87e478f8daa1d76b` |
| [同版本参考 PDF](https://dl.xkwy2018.com/downloads/RK3588/01_Official%20Release/03_Product%20Line%20Branch_AIoT/03_Reference%20Design/01_RK3588_AIoT_REF_SCH/RK3588_AIOT_REF_SCH_V10_20211228.pdf) | `8d6416fe41bcb68d37fa83585685bb782a4390b68979300f2fe75493f499e8d6` |
| [RK3588 硬件设计指南](https://dl.xkwy2018.com/downloads/RK3588/01_Official%20Release/01_Common%20Document/RK3588%20Hardware%20Design%20Guide-V1.0.pdf) | eMMC 8-bit、HS400 与 DDR 电源配置。 |
| [AMPAK AP6275P／PR3 评估板资料](https://www.ampak.com.tw/uploads/files/shares/EVB/Stamp_Type_2T2R/AP6275P%20EVB.pdf) | 模块 PCIe、UART 接入参考。 |

每行 `sheet` 是参考设计印刷的图页编号，不是浏览器 PDF 页码。保留印刷图页 10–26、38、40、42、50、52、59、63、67、92、93 的器件，省去其它备选和扩展。关键选择如下。

- 图页 38 选两颗 LPDDR4X x32，保留 `R3808` 的独立 VDDQ 供电，`R3811` 保持 DNP，不并到 VDD2H。没有把 LPDDR5 电路并入。
- 图页 13 选 `R1306` 起的 eMMC 分支，移除 `R1300–R1305` 的 FSPI 选路。Data Strobe 经 `R4003` 连到 `U4000.H5`。
- 图页 25 的 `R2503`、`R2512` 是 USB 供电开关旁路，均为 DNP。本版保留 `J2500` 与 `J2502`，不放第二个 USB 2.0 口 `J2501` 及其四颗串联电阻。不混放图页 27 的备选 Micro-USB。
- 图页 63 选择标准 AP6275P，按原图说明将 48 脚悬空并省去仅供 PR3 的 `C6307/C6308`，不装图页 62 的 SDIO Wi-Fi。
- 图页 50 的 `R5018/R5039` 也按源 DSN occurrence 属性保留 DNP。DNP 为原理图值旁的装配注记，未生成制造 BOM。
- LPDDR4X 与 eMMC 来源为通用引脚及封装族，尚没有锁定可采购料号。封装名只是线索，不是已经核对过焊盘和机械尺寸的 Footprint。

将本版 U1000 与 [RK3588 手册 Rev 2.2](https://rockchip.fr/RK3588%20datasheet%20V2.2.pdf) 的脚号集合比较，1088 个球位无缺漏。U2200 和 [RK806 手册 Rev 1.4](https://rockchip.fr/RK806%20datasheet%20V1.4.pdf) 的 68 脚与裸露焊盘编号也一致。脚名保留原参考图的写法。手册有追加复用功能和供电并脚后缀差异，不能用这些简化脚名推导 IOC 寄存器值。

正常重绘只用已提交的 `spec/chipboard/terminals.tsv`、Python 和官方 lceda-pro。若要追溯逐脚表，可在 `out/reference/` 保存上述锁定 DSN，调用 EasyEdaTool 的 OrCAD 读入生成独立只读证据和 CSV 网表，再运行 `chipboard.py extract`。源文件不编辑，中间转换不用于摆放和画线。

```powershell
$sample = 'examples/rockchip-factory'
$r = "$sample/out/reference"
easyedatool orcad "$r/aiot.DSN" --netlist "$r/aiot.csv" --out "$r/AIoT-ReadOnly"
python "$sample/scripts/chipboard.py" extract --dsn "$r/aiot.DSN" --source-index "$r/AIoT-ReadOnly/AIoT-ReadOnly.eprj3" --orcad-netlist "$r/aiot.csv" --run board-source-check
git diff --no-index -- "$sample/spec/chipboard/terminals.tsv" "$sample/out/board-source-check/terminals.tsv"
```
