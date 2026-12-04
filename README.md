# pcb-revcheck · PCB 改版验收

离线核对嘉立创 EDA 专业版 PCB 的改版网表和制造约束。比较与制造检查仅使用 Python 标准库，不需要启动 EDA。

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
| 0 | 实际变更符合预期，且所选制造检查通过 |
| 1 | 有非预期变更、漏做变更或制造规则错误 |
| 2 | 输入无效，未进行验收 |

## 制造检查

```powershell
python -m pcb_revcheck dfm path/to/project --rules examples/dfm.toml --json
python -m pcb_revcheck before after --expect expected.json --dfm --json
```

第二条只对新版应用制造规则，网表与制造结果都通过才退出 `0`。不加 `--dfm` 时保留原来的网表验收行为。制造检查同样支持 `--board PCB1`；规则文件可省略，默认值见 [dfm.toml](examples/dfm.toml)。

| 检查项 | 默认行为 |
| --- | --- |
| GND 十字热隔离 | 检查焊盘接触到的同网同层铺铜。直连、不连接、找不到可确认的规则或发散参数无效均报错。没有接触铺铜的焊盘不计入此项覆盖。 |
| DIP / 插件脚与贴片 | 按插件镀孔焊盘铜边到其他贴片器件外廓的最短距离。小于 5 mm 报错，正好 5 mm 通过。默认两面都查，可设 `dip_smd_side = "solder"` 只查焊接面。 |
| 钻孔与焊环 | 区分金属化焊盘孔 PTH、非金属化孔 NPTH 和过孔 VIA，分别检查适用的最小孔径或槽宽、最小焊环。 |
| 板边 | 校验闭合板框，检查钻孔及铜焊盘离外板边和内切口的距离，默认各 0.3 mm。 |

贴片外廓取封装元件外形层与贴片焊盘在器件局部坐标系下的包络，没有外形层时退回焊盘包络。GND 检查只验证已声明的连接方式，不验证客户端重新覆铜后是否实际形成完整热焊辐条。报告涵盖上述规则，不能替代完整 DRC、Gerber 或装配签核。

## 文件格式与范围

- 按位号和焊盘号对比逻辑网络分配。不同版本的内部记录 ID 可以不同。
- 支持嘉立创/EasyEDA 专业版文件夹工程、`.epcb2` 内嵌封装和复合 ID。按文档及归一化 ID 归并记录，较大 ticket 优先，同票时按 V3 取较大的 client。比较和 DFM 都不修改输入。
- 不检查物理断线、短路、阻抗或完整生产资料。不支持旧格式、自动布线和完整画板。原改版示例是自造的最小网表样例，不是可打样项目，也不包含制造检查需要的封装。
- 绘图方向和截图方案见 [技术选型](docs/architecture.md)，可运行验收项见 [目标验收表](docs/acceptance.md)。

格式与检查参考 [EasyEDA Format Skill](https://github.com/easyeda/easyeda-format-skill)、[EasyEDA EPRJ3 Skill](https://github.com/easyeda/easyeda-eprj3-skill)、[嘉立创专业版设计规则](https://prodocs.lceda.cn/cn/pcb/design-design-rule/) 和本地 EasyEdaTool 的 `eprj3.rs`、`dfm.rs`。

#嘉立创EDA AI生态热身赛
