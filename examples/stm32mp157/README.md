# STM32MP157 原理图独立排版

打开 [`MP157-Python.eprj3`](MP157-Python/MP157-Python.eprj3) 可查看八页可编辑原理图。第 P04 页是 STPMIC1 电源，第 P05 页的 J2 与 U11 展示 USB-A 的 D+、D− 从两个符号之间直连，不穿器件框。这是原理图演示，不附 PCB。

同目录的 [`netlist.json`](netlist.json) 是经嘉立创读回逐脚核对过的网表。器件符号和明确 NC 从工程读取，不需要额外下载库。复现时不沿用已保存的器件坐标、页码和导线。功能分组见 [MP157 分组规则](../../skills/easyeda-cli-schematic/assets/mp157-groups.json)。

## 离线预览

在仓库根运行，使用 Python 3.11 或更新版，不需要启动 EDA。

```powershell
$sch = 'skills/easyeda-cli-schematic'
$sample = 'examples/stm32mp157'
$run = 'out/stm32mp157/demo'
python "$sch/scripts/preview_svg.py" "$sample/MP157-Python" --out "$run/view"
```

在浏览器打开 `out/stm32mp157/demo/view/index.html`。

## 从网表重画

沿用上面的变量。重画需要已安装、在 PATH 上可调用的嘉立创 EDA 专业版 `lceda-pro`。每次重跑请用新的 `$run` 目录。

```powershell
python "$sch/scripts/circuit_input.py" "$sample/MP157-Python" --native-netlist "$sample/netlist.json" --name MP157-Python --out "$run/input"
python "$sch/scripts/layout.py" "$run/input/circuit.json" --catalog "$run/input/catalog.json" --rules "$sch/assets/mp157-groups.json" --out "$run/plan.json"
python "$sch/scripts/native.py" "$run/plan.json" --circuit "$run/input/circuit.json" --catalog "$run/input/catalog.json" --out "$run/MP157-Python"
```

生成的 `.eprj3`、每次验收的 JSON 和日志都在 `out/stm32mp157/`。成功时 `cli-audit/verification.json` 的 `ok`、`exact_pin_net_match` 和 `native_drawing_match` 应为 `true`，每页不应有 `wires_through_symbols`。
