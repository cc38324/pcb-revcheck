# 目标验收表

在仓库根目录使用 Python 3.11 或更新版本。网表与 DFM 无额外依赖，CAD 用 `python -m pip install ".[cad]"` 安装可选依赖。下列轻量回归数据在 `tests/fixtures/`。正式工程见 [RK3588](../examples/rockchip-factory/README.md) 和 [STM32MP157](../examples/stm32mp157/README.md)。

| 验收场景 | 运行命令 | 预期结果 |
| --- | --- | --- |
| 同一份工程无改动 | `python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/before` | 退出 0，验收通过且没有焊盘变化 |
| 一项计划内变更 | `python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/after --expect tests/fixtures/revcheck/expected.json` | 退出 0，R1.2 从 LED_A 改到 LED_PWM |
| 同一改动不在计划中 | `python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/after` | 退出 1，R1.2 为非预期 |
| 计划中有变化但未发生 | `python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/before --expect tests/fixtures/revcheck/expected.json` | 退出 1，R1.2 标为未发生 |
| 输入找不到 | `python -m pcb_revcheck tests/fixtures/revcheck/before tests/fixtures/revcheck/no-such-project` | 退出 2，说明为何无法验收 |

自动化回归使用 `python -m unittest discover -s tests -v`。真 DWG 集成测试需将 `PCB_REVCHECK_DWG2DXF` 指向已安装的 `dwg2dxf`，并在同一目录提供 `dxf2dwg` 生成测试图纸。其余 CAD 用例只需要 Python 的 CAD 依赖。手动生成 SVG 前，先创建 `out/cad/`。

| 验收场景 | 预期结果 |
| --- | --- |
| DIP 焊脚到贴片外廓 4.9 mm 和 5.0 mm | 前者报 `DIP_SMD_CLEARANCE`，后者通过该规则 |
| GND 焊盘接触同网铺铜，设置直连或十字热隔离 | 直连报 `GROUND_THERMAL_RELIEF`，有有效发散参数的热隔离通过 |
| `cad inspect tests/fixtures/cad/mechanical.dxf --svg out/cad/mechanical-preview.svg` | 外板框 40 × 30 mm，含一个内切口和 PTH / NPTH 各一个 |
| `cad import tests/fixtures/cad/mechanical.dxf <工程> --replace-outline -o out/cad/mechanical-check` | 原工程不变，新工程内板边闭合，安装孔保留坐标、孔径与镀铜类型 |
| CAD 孔与现有 PCB 孔的位置、尺寸或金属化冲突 | 退出 2，不留下输出 PCB |

这些检查不验证真实铜线是否短路或断开，不以网表和所选制造规则通过作为打样签核。
