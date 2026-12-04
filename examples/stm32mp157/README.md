# STM32MP157 原理图独立排版

打开 [`MP157-Python.eprj3`](hardware/MP157-Python/MP157-Python.eprj3) 可查看八页可编辑原理图。第 P04 页是 STPMIC1 电源，第 P05 页的 J2 与 U11 展示 USB-A 的 D+、D− 从两个符号之间直连，不穿器件框。这是原理图演示，不附 PCB。

- `spec/` 放 [需求说明](spec/requirements.md)、[验收口径](spec/acceptance.md)、[网表](spec/netlist.json) 和 [功能分组](spec/mp157-groups.json)。
- `library/` 说明 [符号](library/symbols/README.md) 和 [封装](library/footprints/README.md) 的工程内嵌来源，不需额外下载。
- `hardware/` 保留原生工程，`out/` 放每次运行的输出。样例不单独建 Git，输入随 Skill 一起提交。

## 离线预览

在仓库根运行，使用 Python 3.11 或更新版，不需要启动 EDA。

```powershell
$sch = 'skills/easyeda-cli-schematic'
$sample = 'examples/stm32mp157'
$run = "$sample/out/demo"
python "$sch/scripts/preview_svg.py" "$sample/hardware/MP157-Python" --out "$run/view"
```

在浏览器打开 `examples/stm32mp157/out/demo/view/index.html`。

## 从网表重画

沿用上面的变量。重画不沿用已保存的器件坐标、页码和导线，需要已安装、在 PATH 上可调用的嘉立创 EDA 专业版 `lceda-pro`。每次重跑请用新的 `$run` 目录。

```powershell
python "$sch/scripts/circuit_input.py" "$sample/hardware/MP157-Python" --native-netlist "$sample/spec/netlist.json" --name MP157-Python --out "$run/input"
python "$sch/scripts/layout.py" "$run/input/circuit.json" --catalog "$run/input/catalog.json" --rules "$sample/spec/mp157-groups.json" --out "$run/plan.json"
python "$sch/scripts/native.py" "$run/plan.json" --circuit "$run/input/circuit.json" --catalog "$run/input/catalog.json" --out "$run/MP157-Python"
```

生成的 `.eprj3`、验收 JSON 和日志都在样例的 `out/`。成功时 `cli-audit/verification.json` 的 `ok`、`exact_pin_net_match` 和 `native_drawing_match` 应为 `true`，每页的 `wires_through_symbols` 应为空。
