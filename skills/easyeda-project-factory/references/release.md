# 制造资料清洁打包

从项目根或实际 `.eprj3` 运行，`$factory` 指向本技能的 `scripts/eda_factory.py`。多块板时用 `--board PCB1` 明确板名。工具在原工程里调用嘉立创 CLI，只读导出，不更改原理图或 PCB，不复制工程，也不下单。[嘉立创 PCB 制造文件 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_manufacturedata.html)

```powershell
python $factory project-status E:/project/Controller-Rev2
python $factory project-release E:/project/Controller-Rev2 --board PCB1
```

1. 只从原工程独立 Git 的干净主分支 HEAD 打包。先保存并提交需求、库和硬件改动。程序核对 PCB 与索引、源文件和 Git 对象，`out/` 必须已忽略且未跟踪。不用上次的提交号给现在的改动起名。
2. 每次开始导出前，**彻底删除**固定的 `out/release/` 和旧 `out/.release-work/`，包括子目录与旧 hash 的文件。在新建的临时目录重新导出。不清空整个 `out/`，不动独立预览、源文件或 Git，不在用户指定的任意目录上递归删除。
3. 用嘉立创重新生成 Gerber ZIP、BOM 和贴片坐标。每个独立交付文件和清单文件名都带**同一个完整 Git 提交哈希**。钻孔随原生 Gerber ZIP，保留板厂识别的 ZIP 内文件名、格式与必要清单。BOM、坐标文件保留客户端导出的内容和编码，不插入哈希列干扰导入。
4. 检查 ZIP 可读、铜层和板框存在，BOM 与贴片坐标有数据。清单记录完整哈希、分支、版次源文件、编辑器版本、各产物的 SHA-256，以及 Gerber ZIP 内各文件的校验值。重查原工程仍处于同一干净 HEAD，再一次性把整包搬进 `out/release/`。导出失败时该目录不能保留旧包，也不放未验完的半包。日志在 `out/.release-work/cli/`。

以后加独立的 PDF、网表、钻孔包或报告时，沿用同一完整 Git hash 命名并登记校验值。导出格式和版本核对不等于板厂或装配验收，设计检查走 [制造与仿真](checks.md)。
