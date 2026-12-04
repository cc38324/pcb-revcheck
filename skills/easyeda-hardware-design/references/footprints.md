# 封装取件、尺寸证据及顶底图核对

## 先找到正确的封装

记录厂家、完整 MPN、厂家的 package drawing code、脚数、EP 定义、器件页/数据手册页，以及来源和库版本。采购料号、3D 模型、原理图符号和 PCB 封装各自是不同的证据。

| 来源 | 获取方式 |
| --- | --- |
| 嘉立创 / 立创商城 | 用 MPN 搜产品页，确认厂家和 C 编号；用 EasyEdaTool 的 `lib pull` 记录到指定的草稿库。也可用嘉立创专业版的系统器件库按型号或 C 编号搜索并导出。 |
| e络盟 / element14 / Farnell | 用完整 MPN 或其订单编号查商品页。在该条目确有 ECAD 下载时选 PCB Footprint，并记录实际库供应商。没有 CAD 按钮不表示封装在下载包里；可用厂家官网或 SamacSys 的同 MPN 搜索核实。 |
| 厂家、SamacSys、Ultra Librarian 等 | 厂家焊盘推荐图是尺寸与脚位的独立依据。下载供应商公开提供的库文件；需要登录时走站点正常下载流程或使用用户提供的文件。不把 STEP 或网页预览冒充可编辑封装。 |

[立创商城 C7593 实例](https://jlcpcb.com/partdetail/TexasInstruments-NE555DR/C7593) · [e络盟同型号 3121192 条目](https://www.element14.cn/texas-instruments/ne555dr/precision-timer-4-5v-16v-100khz/dp/3121192) · [SamacSys Component Search Engine](https://componentsearchengine.com/learn-more) · [Ultra Librarian 搜索](https://cad.ultralibrarian.com/OrCAD/Home) · [嘉立创系统库 API](https://prodocs.easyeda.com/cn/api/guide/cli.html)

用显式路径建立草稿库，不写默认共享库。先确认下载是否实际回执为所需 MPN。

```powershell
New-Item -ItemType Directory -Path out/parts-draft -Force
easyedatool lib pull --lib out/parts-draft C7593 --no-3d --preview
easyedatool lib check --lib out/parts-draft NE555DR
python "$skill/scripts/land_pattern.py" check "$skill/assets/ne555-land-pattern.json" out/parts-draft/footprints/SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL.json
```

以实际返回的封装文件名为准。立创草稿的供应商数据手册链接有时指到另一个 C 编号（例如本次实拉 C7593 的草稿链接含 C9843），要回厂家产品页确认适用的完整 MPN 和封装图，不拿自动填写的链接作唯一依据。

供应商 ZIP 先保留原样并清点内容。KiCad 的 `.kicad_mod` 是封装，`.kicad_sym` 是符号；Altium 的 `.PcbLib` 和 `.SchLib` 同理。完整导入按官方迁移流程在单独 EDA 工程做，保留原始符号、阻焊/钢网、丝印、3D 和封装绑定，再逐脚读回。不能把「只核对普通焊盘」说成已经完整迁移库件。嘉立创的支持版本随客户端变化，批量迁移前核对对应的用户指南。[嘉立创导入 KiCad](https://prodocs.easyeda.com/en/import-export/import-kicad/index.html) · [嘉立创导入 Altium](https://prodocs.easyeda.com/en/import-export/import-altium-designer/)

## 从 PDF 或封装底图生成

1. 找 *Package Outline*、*Recommended Land Pattern*、*Stencil Design* 和引脚表。封装本体、引脚总宽、焊盘外沿和焊盘中心距不要混用。期望值来自标注，不从 PDF 或图片的像素比例猜尺寸。若只有无尺度底图，记录可确认的脚序，等参考尺寸后再画可生产焊盘。
2. 用 `evidence.py --pages` 渲染相应 PDF 页，图上确认单位、脚号及何处是 Top View / Bottom View。相同外形也要对照 pin 1 / A1、缺角、非对称引脚及 EP；底视转换要明确镜像方向，再按约定旋转，不能只旋转来充当镜像。用 1 脚和另外两个锚点确认编号方向，三个点不要共线。
3. 规则封装可直接用 EasyEdaTool 的 `dual`、`quad`、`sot23` 等参数族。`span` 是两排焊盘中心距，若厂图只标外沿，需要减一个焊盘长。也可按 [实测格式示例](../assets/ne555-land-pattern.json) 填每个已确认的焊盘，用 `land_pattern.py build` 得到一个原生设计 `footprints[]` 对象。
4. 生成后在铜层图和装配图里看 Pin 1 标记、尺寸、本体、装配间隙。逐项核对焊盘与符号的脚号、EP 的网络和钢网、槽孔/NPTH/PTH、阻焊桥、防呆及器件装配方向。脚号正确但底视镜像错仍然是错误。

```powershell
python "$skill/scripts/evidence.py" datasheet.pdf --pages 8-10 --out out/package-evidence
python "$skill/scripts/land_pattern.py" build reviewed-land-pattern.json --out out/footprint.json
python "$skill/scripts/land_pattern.py" check reviewed-land-pattern.json downloaded.kicad_mod
```

- `reviewed-land-pattern/v1` 用统一的 `unit`，原图平面坐标都转换成 X 右、Y 上再抄录。`origin` 为本体中心或确认过的原点；`view` 写 `top` / `bottom`，底视必须声明 `mirror: "x"`（反转 x）或 `"y"`（反转 y）。`rotation` 是镜像后的逆时针角度。期望脚号（含 EP/A1 等）、厂家页码证据和未决项都显式记录。
- `check` 支持 PartsLib 原生 footprintDoc JSON、单一 EasyEDA 封装文档、KiCad `.kicad_mod` 的普通焊盘。默认几何差超过 0.02 mm 时报告，阈值只是比对公差，不是厂商验收公差。可用 `--rotate-deg` 和 `--offset-mm` 指定已确认的对齐方式。特殊 padstack、异形焊盘、槽孔或偏心孔用原生 CAD 和厂图叠查，不自动降级成矩形。数字通过不代表丝印和钢网通过。
- 真实例子。TI 的 NE555DR D0008A 推荐图写 1.27 mm 脚距、5.4 mm 行距、1.55 × 0.60 mm 焊盘。立创 C7593 下载件脚号一致，但行距约 5.20 mm、焊盘长约 1.80 mm，焊盘形状也不同。报告这个差异，不能仅凭它断言某一版不能生产。该示例使用 TI 推荐图。[TI NE555 数据手册，第 30–32 页](https://www.ti.com/lit/ds/symlink/ne555.pdf#page=31)
