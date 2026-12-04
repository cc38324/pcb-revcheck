# RK3588 与 RK806-1 验证试板

[`board.toml`](board.toml) 是试板的设计输入，包含已确认的少量引脚和接地例外。配合 [`board-rules.json`](../spec/board-rules.json) 检查规则绑定。本目录没有已布线的 `.eprj3` 或可生产的硬件。

已有 `factory build` 生成的两个器件草稿库时，可用 [`scripts/run_demo.py`](../scripts/run_demo.py) 生成独立试板数据，输出到样例 `out/`。[`scripts/verify_rk806_stencil.py`](../scripts/verify_rk806_stencil.py) 只在临时试片上验证钢网几何。

```powershell
$sample = 'examples/rockchip-factory'
$run = "$sample/out/board-check"
$soc = "$sample/out/library-build/rk3588"
$pmic = "$sample/out/library-build/rk806-1"
python "$sample/scripts/run_demo.py" --rk3588 $soc --rk806 $pmic --out "$run/RK3588_RK806_Factory_Review"
python "$sample/scripts/verify_rk806_stencil.py" $pmic --out "$run/stencil-audit.json"
```

将 `$soc`、`$pmic` 设为实际草稿目录。脚本依赖本机可调用的 EasyEdaTool，可以指定 `--tool`。
