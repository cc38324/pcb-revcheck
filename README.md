# pcb-revcheck · PCB 改版验收

离线核对嘉立创 EDA 专业版 PCB 改版中，哪些器件的焊盘改了网络，实际变更是否与预期一致。核心不安装 EDA 或 Node.js，仅读文件。

## 快速运行

需要 Python 3.11 或更新版本。在仓库根目录即可运行，不用安装第三方模块。

```powershell
python -m pcb_revcheck examples/before examples/after --expect examples/expected.json
python -m pcb_revcheck examples/before examples/after --json
python -m unittest discover -s tests -v
```

第一条命令应列出 `R1.2` 从 `LED_A` 改到 `LED_PWM`，并输出「验收通过」。第二条省略预期清单，同一变化会被报告为「非预期」。支持工程目录、`.eprj3` 索引路径或直接指定 `.epcb2`。目录有多块 PCB 时用 `--board PCB1` 明确选择。

预期清单是 JSON 数组。每项写 `ref`（位号）、`pad`（焊盘号）、`before`（原网络）、`after`（新网络）。用 `null` 表示这一侧没有分配网络。允许的变化必须与实际结果精确匹配，漏做和多做都会报告。

| 退出码 | 意义 |
| --- | --- |
| 0 | 实际变更符合预期 |
| 1 | 有非预期变更，或预期变更没有发生 |
| 2 | 输入无效，未进行验收 |

## 第一版范围

- 按位号和焊盘号对比逻辑网络分配。不同版本的内部记录 ID 可以不同。
- 支持 V3 文件夹工程中 `.epcb2` 的复合 ID 焊盘记录。按文档、ticket 和 client 归并活动记录，避免把旧记录当现状。
- 不检查铜线几何、物理断线或短路，也不修改工程。不支持旧格式、自动布线和完整画板。示例是自造的最小文件格式样例，仅用来复现 CLI，不是可打样项目。
- 绘图方向和截图方案见 [技术选型](docs/architecture.md)，可运行验收项见 [目标验收表](docs/acceptance.md)。

格式参考 [嘉立创命令行用户指南](https://prodocs.lceda.cn/cn/api/guide/cli.html) 和 [V3 文档格式](https://prodocs.lceda.cn/en/format/index/)。

#嘉立创EDA AI生态热身赛
