# 从创建到改版，始终使用原工程 Git

把 `$factory` 设为本技能的 `scripts/eda_factory.py`。新工程直接在选定的最终目录建立独立仓库和首个提交。默认用官方 CLI 初始化一张原理图和一块 PCB。只要原理图时显式加 `--schematic-only`。Git 作者使用本机既有设置。

```powershell
python $factory project-init E:/project/Controller-Rev2 --name "控制器二代"
python $factory project-status E:/project/Controller-Rev2
```

已有工程不重建，不复制，不隐式初始化或提交别人未确认的变更。需要按项目建立 Git 基线时，由用户指定原工程目录和基线，再原位建立。对于已有主分支但不在该分支的工作区，先保留工作并核对可快进关系，不能无损归并则说明原因。

## 从许愿到原理图和 PCB

记录输入电压、负载/时序、接口、机械边界、板厂工艺、目标复用模块和验收口径。使每段电路有所属功能组，而不是按参考图的位置机械搬运。

1. 有参考原生工程先只读核对原理图网表、位号、管脚与 PCB。可用 `inspect REF --ref U1 --ref C5` 列出所选位号及连向外部的网络。仅有参考 PDF/位图时，把未知连线列为待确定。抽取模块时登记来源、明确端口、合法电源合并规则、器件和版次。
2. 用嘉立创专业版官方 API 或编辑器在目标工程中放置、连接和保存。原理图由已确认网表与库决定，优先短实线和可追踪的电源/信号标记，按功能组排版。只读规划可用仓库的原理图辅助脚本生成候选数据，不对已有板执行重建。使用只读参考时，允许抽取实际模块，禁止复制整板作为工作目录。
3. 复用布局/铜需要真实原生参考、端口到焊盘对应关系、三个几何锚点及实际叠层。先在目标工程里校对拟导入区域和坐标。对经过盲埋孔、差分与高速、多层铺铜或板边的完整模块，使用原生复用模板并重验实际布线、回流、摆件和板厂能力。没有实际证据不报“已移植”。[嘉立创复用模块](https://prodocs.lceda.cn/cn/schematic/place-reuse-block/) · [原生模板更新布局布线](https://prodocs.lceda.cn/cn/pcb/design-update-place-and-route-from-reuse-template/index.html)
4. 保存后从原工程重新读取官方网表、图页和实际铜，按要求跑 ERC、DRC、DFM 与 SI/PI。对物理变化核对板外形、孔型和关键净距，对原理图核对脚号、跨页连接和图签。缺项或失败保留在回执中，不把重新生成说成修复。

## 改版、验证和提交

记录计划允许的位号、脚号、旧网和新网。变化清单 JSON 是 `[{"ref":"R1","pad":"2","before":"LED_A","after":"LED_PWM"}]`。未知或未接不要用空白网名，显式写 `null`。保持无关器件、板边和铜不动。

```powershell
python $factory project-review E:/project/Controller-Rev2 --base HEAD --expect approved-eco.json
git -C E:/project/Controller-Rev2 diff --check
git -C E:/project/Controller-Rev2 diff
python $factory project-commit E:/project/Controller-Rev2 --file Controller-Rev2.eprj3 --file pcb/PCB1.epcb2 -m "调整 LED 控制网络"
```

`project-review` 直接读 Git 历史中的 PCB，逐焊盘对照工作区，不签出基线。该命令只验收网络分配，不验证铜、机械或规则。提交前再核对这些实际变更。真实设计文件尚有别人未提交的改动时不覆盖、不代为提交。原位写盘前先保存并关闭同一文档的其他写入会话，避免编辑器回写旧内容。
