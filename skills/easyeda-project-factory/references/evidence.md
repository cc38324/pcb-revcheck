# 手册、封装、参考电路和供应链

设 `$factory` 为本技能的 `scripts/eda_factory.py`。原件只读取，版次、来源、SHA-256 和确认范围列在证据中。

```powershell
$sample = 'examples/rockchip-factory'
$run = "$sample/out/evidence"
python $factory datasheet fetch "$sample/library/profiles/rk3588.json" --sources "$run/sources"
python $factory datasheet audit "$sample/library/profiles/rk3588.json" --sources "$run/sources" --out "$run/rk3588-evidence.json"
python $factory paper reference.pdf --pages 3,6-8 --out evidence/schematic
python $factory land build reviewed-land-pattern.json --out evidence/footprint-dimensions.json
python $factory netlist normalize reference.enet --out evidence/reference.json
python $factory supply --spec skills/easyeda-project-factory/assets/lcsc-rk806.json
```

- **复杂手册**。先对照资料版本、完整后缀、实际引脚表、复用、封装图、方向与机械尺寸。RK3588 不能替代 RK3588S，RK806-1 与其他后缀分开。BGA 核对 A1、缺球、底视镜像和球坐标。QFN 核对编号、EP、钢网分窗和阻焊桥。尺寸或功能有冲突时独立复核，不输出可生产结论。
- **封装来源**。嘉立创 EDA 系统库按厂家与立创 C 编号检索，导出后读回。e络盟等按 MPN 找厂商或页面提供的原生 ECAD，并用厂家推荐图独立核对。STEP 不是焊盘封装。仅有本文的封装尺寸草稿时，不把它作为正式库加入装板 BOM。
- **参考电路**。从原始网表或导出的逐脚网表优先核对实际连接。从 PDF/位图标注功能块、页、局部证据和端点。核对相交线、连接点、极性、跨页和 NC。按位号与脚号与已核对元件库绑定，未读清的连接保留在 unresolved。
- **规则**。线宽、差分间距等按客户端原生字段绑定实际板网。去耦距离、回路、热工况、工艺例外等按目标板和位号验证。数值缺依据不填。使用项目内的规则文件和可追踪验收，不移植无关位号。
- **供应复查**。`supply --spec parts.json` 或 `supply --bom export.csv --boards 3` 按精确 C 编号查询并对照 MPN、厂家和封装，汇总实际需求。只写零售数量、日期和证据，不表示贴片排产。未知不是零，替代候选不自动换料，不修改 BOM 或下单。[立创商城 RK806-1 条目](https://www.lcsc.com/product-detail/C5156483.html)
