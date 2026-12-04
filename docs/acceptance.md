# 目标验收表

在仓库根目录使用 Python 3.11 或更新版本。CLI 不安装 EDA 或额外依赖。

| 验收场景 | 运行命令 | 预期结果 |
| --- | --- | --- |
| 同一份工程无改动 | `python -m pcb_revcheck examples/before examples/before` | 退出 0，验收通过且没有焊盘变化 |
| 一项计划内变更 | `python -m pcb_revcheck examples/before examples/after --expect examples/expected.json` | 退出 0，R1.2 从 LED_A 改到 LED_PWM |
| 同一改动不在计划中 | `python -m pcb_revcheck examples/before examples/after` | 退出 1，R1.2 为非预期 |
| 计划中有变化但未发生 | `python -m pcb_revcheck examples/before examples/before --expect examples/expected.json` | 退出 1，R1.2 标为未发生 |
| 输入找不到 | `python -m pcb_revcheck examples/before examples/no-such-project` | 退出 2，说明为何无法验收 |

自动化回归使用 `python -m unittest discover -s tests -v`。预览、PNG 截图和真实走线检查尚未实现，不以逻辑网表通过作为打样签核。
