# AI 提示词模板库（PROMPTS）

本文档提供**可直接复制发给任意 AI Coding Agent**（Claude Code / Codex / Cursor / DeepSeek / Qwen / Trae / OpenCode / Antigravity 等）的标准化提示词。所有工作流均基于仓库根目录 [AGENTS.md](../AGENTS.md) 与 [skill/SKILL.md](../skill/SKILL.md)，**零模型绑定、零插件/MCP 样板、纯命令行与 Python 标准库直跑**。

---

## 模板 1：零基础一键安装与全栈自检（首次上手直接发这句）

```text
请阅读仓库根目录的 AGENTS.md 与 README.md，帮我完成 jlc-eda-xray-guard 的本地配置与自检：
1. 检查 Python 版本（>=3.10）并以可编辑模式安装（或配置 PYTHONPATH=src）；
2. 运行 `jlc-xray-guard doctor` 汇报官方 lceda-pro CLI 与可选 C++20 原生内核状态；
3. 运行 `python -m unittest discover -s tests -v`（Windows 用 `py -X utf8 -m unittest discover -s tests -v`）确认全部单测通过；
4. 用简洁表格输出环境状态与 5 条最常用命令。
```

---

## 模板 2：给任意嘉立创板子做打板前「全套体检 + 可视化交付」（最常用）

> 将 `<你的工程路径>` 替换为你的 `.eprj3` 文件夹、`.eprj3` 文件、`.epcb2` 或 `.epro2` 路径。

```text
请严格遵循 AGENTS.md 的只读与退出码纪律，对我的嘉立创工程 `<你的工程路径>` 做打板前全面体检，严禁猜测：
1. 运行 `jlc-xray-guard audit <路径> --json` 检查全部 10 道几何/DFM/6-Hop 同构门禁；
2. 若工程包含原理图目录，运行 `jlc-xray-guard schdiff <路径> --json` 做离线原理图↔PCB 逐脚网表对账；
3. 若 `doctor` 显示本机已编译 C++20 内核，追加运行 `jlc-xray-guard native-audit <路径> --json`；若已装 lceda-pro，追加隔离运行 `jlc-xray-guard drc <路径> --json`（未装则如实标 UNKNOWN）；
4. 导出三份零外链离线可视化报告：
   - `jlc-xray-guard report <路径> -o out/report.html`（10 关交互体检 + 板厂阈值滑块）
   - `jlc-xray-guard view3d <路径> -o out/board3d.html`（3D 悬空栈层炸开 + 网络高亮）
   - `jlc-xray-guard bundle <路径> -o out/studio.html`（2D X-Ray 链路高亮 + 2×2 找茬 + 虚拟万用表）
5. 按「致命 ERROR（含 rule_id、毫米坐标、网络、根因、修改建议）→ WARN 告警 → SCH 对账结论 → 导出文件路径」汇报。
```

---

## 模板 3：多通道 / 复用电路「0-DRC 隐藏错连」深度找茬

```text
请运行 `jlc-xray-guard iso <你的工程路径> --json` 执行 G45 6-Hop 多路复用子图同构审计：
1. 汇报识别到的复用元件簇数量、总审计引脚数与一致率；
2. 逐条列出 `fatal` 差异（位号、引脚、网络、精确毫米坐标、缺失链路与多余链路）；
3. **不要擅自传 `--allow-diff` 掩盖差异**：先区分「有意单路共享外设（如板载唯一 NTC）」与「真实错连/漏件/反接」，列清单等我确认后再决定是否豁免。
```

---

## 模板 4：按不同板厂工艺实时切换 DFM 门槛

```text
请用 `jlc-xray-guard audit <你的工程路径> --via-annular 0.10 --via-wall 0.35 --edge-clearance 0.40 --min-trace-warn 0.15 --json` 按高可靠板厂标准重跑体检，并对比默认 JLC 6 层基线新增的违例项，导出 `out/strict_report.html` 给我用滑块核查。
```

---

## 模板 5：按需现改一条自定义检查规则（展现纯 Python 零门槛优势）

```text
请阅读 `src/jlc_xray_guard/rules_gate.py`，新增一条针对我这块板子的自定义检查规则：<描述规则，例如“检查所有大电流网络走线宽度是否 >= 0.6 mm”>：
1. 保持零第三方依赖与 `schema_version: "1.0"` 诊断结构；
2. 在 `tests/test_suite.py` 补充对应回归测试并跑通全部 unittest；
3. 对 `<你的工程路径>` 实跑 `jlc-xray-guard audit --json` 汇报新增检出与耗时。
```

---

## 模板 6：30 秒复现本仓库全部 4 组公开正负用例（评审 / 跨模型横向验收）

```text
请保持只读，依次运行命令行核验本仓库 `examples/` 下全部 4 套脱敏公开工程并汇总实测退出码、耗时与检出明细：
1. `jlc-xray-guard audit examples/buck_40v3a_module --json`（预期 PASS，exit 0）
2. `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` + `schdiff`（预期全 PASS，411/412 同构，841 脚 0 错网）
3. `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9 --json` + `schdiff`（预期 FAIL exit 2，精准抓出 `[25.4, 63.5]` 的 L1 90° 拐角、CH2 栅极 6-Hop 同构异常与 `R_GH2U.2` 跨文档错网）
4. `jlc-xray-guard audit examples/esc_single_40x40 --json`（预期 FAIL exit 2，检出真实旧板多类 DFM 缺陷）
并选其中一块生成 `out/report.html` 与 `out/board3d.html` 验证可视化流水线端到端可用。
```
