---
name: easyeda-pcb-assembly
description: 在已有嘉立创专业版工程中增量修改 PCB，从立创料号或公开模型 UUID 取得 STEP，并按实际板框、孔、板面和位号生成可复核的电路板三维装配。适用于从原理图改板、复用库件和检查板模。
---

# 增量改板与三维装配

以下命令从包含 `pcb_revcheck` 的工具仓库运行。工程参数指向用户的原生 `.eprj3`。先确定板名，再分别处理每块板。首次拉取或刷新供应商 STEP 时需要 CadQuery 验证实体，导出装配也使用该依赖。用 `python -m pip install ".[assembly]"` 安装。

## 从原理图改现有板

用 `skills/easyeda-project-factory/scripts/eda_factory.py project-status <工程>` 检查原路径和分支。读取已保存的图页、器件、封装及旧 PCB。按位号、引脚号、新旧网络列出实际改动，另列尚未放置、封装变化和待核件。厂商图和供应商库的孔径或针号有差异时，把依据和采用的值留在项目输入中。

用 `pcb_revcheck.native_eco.NativeEco` 在内存中编辑已有活动记录、补入所需库文档和新记录。具体器件、坐标、旋转角、保留铜和净距属于调用项目。改焊盘网络时，追到旧铜的分支，重新复核焊盘、走线和过孔形成的实际连通。将候选结果重新解析，用 `python -m pcb_revcheck copper <工程> --board <板名> [--rules copper.toml] --json` 离线核对多层铜连通、异网间距、丝印与焊盘间距（含 `layerIdReplacements`）、高速差分回流和去耦回路，核对受影响的网络、无关铜和板框后再在目标原路径保存。用项目的原生网表读回和 DRC 核实板名、位号、面、角度、编号焊盘及飞线。

## 拉取和配准模型

```powershell
python -m pcb_revcheck model-fetch C165948 --mpn TYPE-C-31-M-12 --cache ./out/step-cache
```

记录返回的完整厂号、模型 UUID、来源及 STEP 摘要。已有确切模型 UUID 时，可把它放在料号位置；要证明料号与模型的对应关系，另需供应商记录。需要核对远端更新时加 `--refresh`。相同封装可复用几何，但料号证据要分开记录。未落板的器件不进入当前装配。板上料号仍旧时，装配采用已放置的封装，目标型号可单独保留供试装。

## 导出电路板模型

```powershell
python -m pcb_revcheck assembly3d ./hardware/Example.eprj3 --board Base --thickness 1.6 --models ./library/assembly.json --out ./out/Base.step
```

板厚单位为 mm，取项目实际叠层值。省略 `--models` 可先检查裸板。清单按位号索引，模型路径相对于清单：

```json
{"J1": {"step": "connector.step", "anchor": [0, 0, 0]}}
```

以元件模型自身坐标确定锚点和安装面，核对一脚、偏置与旋转。插件引脚应穿过板孔，底面器件的本体应落在板底。自动居中仅用于已经确认几何中心和接触面都合适的模型。分别报告已配准的库模型、尺寸包络、裸焊盘和未落板器件。导出后重新打开 STEP，核对实体、装配变换及边界。用真实插头、锁扣和线束的尺寸另验装配间隙。
