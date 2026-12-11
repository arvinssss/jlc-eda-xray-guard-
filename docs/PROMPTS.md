# AI 提示词模板库（PROMPTS）

本文档为使用 `jlc-eda-xray-guard` 的工程师、开源社区用户及评审人员提供**可直接复制发送给任意 AI Coding Agent**（Antigravity / Claude Code / Cursor / Codex / Trae / QwenCode / 嘉立创专用 Agent）的标准化提示词。

> **使用前提**：在工作区打开本仓库，或已按 `README.md` 配置好 `jlc-xray-guard` CLI / MCP Server。如需要 AI 自动改板，建议同时挂载官方 `lceda-pro --mcp stdio`。

---

## 模板 1：零基础一键安装与环境自检（第一次用直接发这句）

```text
请阅读当前仓库的 README.md 和 skill/SKILL.md，帮我完成 jlc-eda-xray-guard 的本地环境配置与自检：
1. 检查 Python 版本（>=3.10）并以可编辑模式安装（或配置 PYTHONPATH）；
2. 运行 `jlc-xray-guard doctor` 检查本机嘉立创 EDA 专业版 CLI（lceda-pro）是否可用；
3. 运行 `python -m unittest discover -s tests -v` 验证全部离线与 MCP 测试通过；
4. 给我生成一份可直接粘贴到我当前 AI 工具里的双 MCP 配置（lceda-official + jlc-xray-guard），并用简洁表格汇报环境状态。
```

---

## 模板 2：给自己的嘉立创板子做打板前「全面体检」（最常用）

> 把 `<你的工程路径>` 替换为你的 `.eprj3` 文件夹、`.eprj3` 文件、`.epcb2` 或 `.epro2` 路径。

```text
请使用 jlc-eda-xray-guard（优先走 MCP 工具，未挂载 MCP 则调用 CLI）对我的嘉立创工程 `<你的工程路径>` 做打板前只读全面审计，要求严格基于工具实测结果，禁止猜测：
1. 运行 `audit_board`（或 `jlc-xray-guard audit <路径> --json`）检查游离 90° 直角、锐角蚀刻陷阱与多路复用 6-Hop 同构；
2. 若本机已装嘉立创 EDA 专业版 v4.1.70+，运行 `run_native_drc`（临时副本隔离，不得修改原工程）；若未安装则如实标注 UNKNOWN；
3. 调用 `export_audit_html` 导出单文件离线 X-Ray 审板报告 `out/review.audit.html`；
4. 按「致命 ERROR（含精确毫米坐标、网络、根因、修改建议）→ WARN 告警 → 通过项统计 → 离线审板报告路径」输出工程师级审板结论。
```

---

## 模板 3：多通道 / 复用电路「0-DRC 隐藏错连」深度找茬

> 适用于四合一电调、多相降压电源、多通道采集板等复用设计。

```text
请使用 jlc-eda-xray-guard 对 `<你的工程路径>` 执行 6-Hop 多路复用子图同构审计（`check_isomorphism` / `jlc-xray-guard iso <路径> --json`）：
1. 列出识别到的全部复用元件簇数量与总审计引脚数；
2. 对每一条 `fatal` 差异，清晰说明哪一路的哪个元件/引脚与多数通道不一致（缺失了什么链路、多出了什么链路、精确坐标在哪里）；
3. **不要擅自加 `--allow-diff` 跳过差异**：请先判断哪些像「有意单路共享外设（如整板唯一 NTC/调试口）」，哪些像「真实画错/漏件/反接」，列清单让我确认后再决定是否豁免。
```

---

## 模板 4：双 MCP 闭环自动修板（诊断 → 改板 → 重验归零）

> 需要同时启用 `jlc-xray-guard` 与官方 `lceda-pro --mcp stdio`。建议先在备份副本上执行。

```text
请严格遵循 skill/SKILL.md 的闭环流程，对 `<你的工程路径>` 执行「诊断 → 自动修复 → 复验归零」：
1. 先用 `jlc-xray-guard` 的 `audit_board` 获取完整 Diagnostic JSON，按坐标列出所有 ERROR；
2. 针对每条 ERROR，结合其 `xy_mm`、`net` 和 `suggested_fix`，通过官方 `lceda-pro` CLI/MCP 实施最小化定点修复（如将游离 90° 折弯改为 45° 倒角、修正错连网络）；
3. 每修完一轮必须重新运行 `audit_board` 与 `run_native_drc`；
4. 在 `audit_board` 的 `pass == true` 且原生 DRC 返回 `0` 之前，**禁止宣称修复完成**。最终汇报修改前后对比表与验证退出码。
```

---

## 模板 5：30 秒一键复现本仓库 4 组正负测试用例（评审 / 体验专用）

```text
请不要修改任何工程文件，使用 `jlc-xray-guard` 依次对本仓库 `examples/` 下的 4 套脱敏公开工程执行复现验证：
1. `examples/buck_40v3a_module`（预期 PASS，exit 0）
2. `examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9`（预期 PASS，exit 0，411/412 引脚严格同构）
3. `examples/fault_injection_demo --allow-diff U_M*.9`（预期 FAIL，exit 2，精准抓出 `[25.4, 63.5]` 的 L1 90° 折弯与 CH2 栅极错连）
4. `examples/esc_single_40x40`（预期 FAIL，exit 2，检出旧板 2 处 90° 折弯与 6 处锐角告警）
请汇总每组的实测退出码、耗时、检出数量，并针对案例 3 解释为什么这种错误容易绕过常规 DRC 以及如何修复。
```

---

## 模板 6：交互式可视化审板与冷态万用表点测启动

```text
请帮我运行 `jlc-xray-guard studio --root <你的工程根目录> --port 8765` 启动本地 PCB X-Ray 审板透视台，并告诉我：
1. 本机访问地址（以及如果需要用 iPad/手机同 Wi-Fi 审板，应加什么 `--host` 参数）；
2. 如何用「模式 B 2×2 同构找茬」和「快捷键 D 虚拟数字万用表」在打板前核对电源轨短路与芯片引脚。
```
