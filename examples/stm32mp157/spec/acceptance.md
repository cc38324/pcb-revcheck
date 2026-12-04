# STM32MP157 样例验收

按 [样例入口](../README.md) 重画。通过条件如下。

- 保存并重开八页原理图。289 个器件和 1,262 个接网引脚与基线逐脚一致，204 个明确 NC 无新增或遗漏。
- `verification.json` 的 `ok`、`exact_pin_net_match`、`native_drawing_match` 为 `true`，所有图页的 `wires_through_symbols` 为空。
- P04 从 U4 能沿实线读到 L1～L4 和 5V 并联输入电容。P05 的 J2 到 U11 保留两条器件间直连线。
- 离线 SVG 从实际保存的 `.esch2` 读取，八页可查看，没有未渲染图元。
