# 参考电路复原

优先从原生可编辑设计或网表取电气连通；PDF 和位图用于读连接意图、位号、值、标注与功能块。如果两者冲突，不静默合并。按来源版本定位到具体引脚并记录最终采用的关系。

## 有网表

```powershell
python "$skill/scripts/netlist.py" normalize reference.enet --out out/reference.normalized.json
python "$skill/scripts/netlist.py" bind design.toml out/reference.normalized.json --out out/design.bound.json --blocks-report out/blocks.json
```

支持嘉立创专业版 `.enet` 的 `components / props / pinInfoMap`、EasyEdaTool 的逐脚 CSV、Protel 方括号/圆括号文本 `.net`、KiCad S 表达式和 XML 导出。不同厂牌相同扩展名不强行猜格式。原生 Altium、OrCAD 等可先用 EasyEdaTool 对应导入或源 EDA 的网表导出功能得到受支持的网表。`netlist.py` 只取电气连接和可用器件属性，不从参考布局带入 PCB 规则。参考位号、网络名、脚号需要改动时，建立目标版的审核网表并记下映射；不会自动按相似名字合并电源地、差分或总线。 [嘉立创 ENET 规范](https://github.com/easyeda/easyeda-netlist-format/blob/main/easyeda-pro-netlist-format.md)

## 只有 PDF 或位图

```powershell
python "$skill/scripts/evidence.py" reference.pdf --out out/pdf-index
python "$skill/scripts/evidence.py" reference.pdf --pages 3,6-8 --out out/pdf-pages
python "$skill/scripts/evidence.py" reference.png --crop 100 120 1600 1050 --out out/image-region
```

证据报告记录源文件 SHA-256、实际 PDF 页码、PDF 文字坐标或位图裁切区。PDF 文字层用来搜位号、引脚和标签，不能用文字顺序判连通；从渲染图实际沿线追节点。扫描件或照片先按区域放大，必要时 OCR 只认字，连线由视觉复核。导线交叉核对节点点标，端点核对是否确实落在引脚上；检查隐藏电源脚、跨页端口、电源标记、No Connect 叉号、总线入口，以及模糊的 R/Ω、1/I、O/0 等字符。

按以下方式建可核验的记录：

- 每个端点保存 `ref`、字符串 `pin`、网络 `net`、`evidence`。证据写具体文件页/图号/局部或像素区，不写「看起来接上」。网表读出的同一端点出现不同网络时必须解决冲突。
- `net: null` 仅表示未连接，不自动变成合法 NC。KiCad 导出若含 `unconnected-…` 虚拟网络，先回图确认它是未接端点而非真实网络名。确认其设计意图后，在目标器件 `nc` 显式声明。未辨认的线或脚写入 `unresolved`（建议含候选、来源区域和所需资料）；不把待确认项塞进任意网络。脚本允许保存草案，但拒绝将有未决项的网表绑定为定稿。
- 用厂家引脚表独立检查逻辑脚名/物理脚号、供电与极性。以 `reviewed-pin-net/v1` 记录实际要做的电路，区分从资料照录、等效重画和主动变更。结构可参考 [NE555 样例网表](../assets/ne555-reference.json)。

## 按功能组织

先列输入、电源、主控制/核心、接口、驱动/输出、保护或调试等实际存在的块，再为每个器件分配唯一的 `parts[].group`。每块写名称、器件及主要输入输出。去耦和反馈跟所属器件，跨块按同名网络标注；跨页使用实际跨页端口而不是只画外观相同的线。块的顺序按电源与信号流组织，不按参考图位置机械照搬。核对 `blocks.json` 中的跨块网络，特别是 GND / AGND、电源域、电平和差分极性。
