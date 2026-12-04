# RK3588 样例的原生工程与规则验证输入

[RK3588-CarDisplay](RK3588-CarDisplay/RK3588-CarDisplay.eprj3) 是本目录唯一可编辑的项目。用嘉立创 EDA 专业版打开索引，保留同目录的 `sch/` 文件。它是基于 CM3588 模组的车机屏幕载板原理图，不含 PCB。

[车机需求](../spec/car-display/requirements.md) · [验收和联调](../spec/car-display/acceptance.md) · [脚位与器件来源](../library/car-display/README.md)

原生输出基于 [载板电路输入脚本](../scripts/car_display_design.py)，不用旧版工程几何。要从已保存工程复验，在仓库根执行：

```powershell
python examples/rockchip-factory/scripts/draw_car_display.py verify --run verify-car-display
python skills/easyeda-cli-schematic/scripts/preview_svg.py examples/rockchip-factory/hardware/RK3588-CarDisplay --out examples/rockchip-factory/out/car-display-preview
```

`prepare` 可只计算原理图布局和端点输入，对原工程不作写入。项目初次创建通过 `draw` 原位建在上述最终地址，已存在时拒绝重建。原位增量变更遵循仓库主分支和嘉立创客户端的保存流程。

[`board.toml`](board.toml) 保留原有 RK3588/RK806-1 小范围规则试板的数据，请勿和车机项目连通性合并。它与 [试板规则](../spec/board-rules.json) 记录 USB2 局部规则和定点接地例外，不是已布线 PCB。
