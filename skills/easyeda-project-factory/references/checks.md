# 制造、机械和仿真

设 `$factory` 为本技能的 `scripts/eda_factory.py`。制造、仿真和项目文件检验都读取已保存的目标工程。

## 制造与机械

```powershell
python $factory dfm E:/project/Controller-Rev2 --rules tests/fixtures/dfm/defaults.toml --json
python $factory batch-dfm boards.json --out boards-dfm.json
python $factory copper E:/project/Controller-Rev2 --board Main --rules spec/copper.toml --json
python $factory cad inspect drawing.dxf --json
python $factory cad inspect drawing.dwg --dwg-converter C:/tools/libredwg/dwg2dxf.exe --json
python $factory cad import drawing.dxf E:/project/Controller-Rev2 --in-place
```

导入命令只改目标工程，拒绝工程副本输出。已有板边且确有意替换时显式给 `--replace-outline`。默认认 `OUTLINE`、`PTH`、`NPTH`，也可显式映射。缺单位先确认 `--units mm`。按孔属性不按孔径区分 PTH/NPTH。预览坐标、旋转、板边切口和孔径。写入会清空受影响的覆铜缓存，保留铺铜定义，然后在原工程重新覆铜和检查。确认 Git diff 仅含板及索引的预期变化。

DFM GND 默认检查与该焊盘相接的同网同层铺铜。指定直连例外写 `[[dfm.ground_exceptions]]`，限定 `ref`、`pad`、`net`、`layer`、`reason`，且按目标板独立核对。DIP 按插件镀孔焊盘铜边到其他贴片器件外廓最短距离，默认小于 5 mm 报错，正好 5 mm 不报。另查板边、孔环、过孔等。查看计数，零条命中不等于已验证全部条件。

多板清单示例 `{"schema":1,"projects":[{"name":"control","project":"control-directory","rules":"control-dfm.toml"},{"name":"io","project":"io-directory"}]}`。用原生 DRC/ERC 补足 DFM，图纸或铜尚不全时明确写范围。

## 仿真和规则

`simulate` 对声明的线性 R/L/C/V/I 小电路运行瞬态，导出 CSV 与判定报告。[RC 输入](../assets/rc-sim.json) 可作为起点。参数用欧姆、亨、法、伏、安、秒。对真实板脚的连接可用 `board_binding` 核对。把步长做收敛性验证。开关或非线性电路使用真实厂家模型与相应仿真器。

SI/PI 验证首先记录目标板物理叠层、铜、参考平面、实际端点、驱动/终端模型、允许压降、负载电流和温度工况。先用 `python -m pcb_revcheck copper` 量化检查多层物理连通、异网间距、差分对内与源同步组间线长差、终端距、相邻层/跨层参考地覆盖率、换层回流地孔距离、电源网细颈长度和芯片去耦回路；再将原生 SI/PI 能力或其他已准许求解器的输入与报告绑定到目标项目及 Git 提交。独立检查差分极性、目标阻抗、去耦与回流、温升或压降。无真实模型的估计不冒充芯片波形，DC 压降不等同宽带 PDN。多层复杂板需要另外检查 DDR 时序、PDN 与装配，不从局部测试板外推。
