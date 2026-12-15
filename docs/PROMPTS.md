# AI 提示词模板库（PROMPTS）

本文档提供**可直接复制发给任意 AI Coding Agent**（Claude Code / Codex / Cursor / DeepSeek `dsh` / Qwen / Trae / OpenCode / Antigravity 等）的标准化提示词。所有工作流均基于仓库根目录 [AGENTS.md](../AGENTS.md) 与 [skill/SKILL.md](../skill/SKILL.md)，**零模型绑定、零插件/MCP 样板、纯命令行与 Python 标准库直跑**。

---

## 模板 1：零基础本地配置与全栈自检（首次上手）

```text
请阅读仓库根目录的 AGENTS.md 与 README.md，帮我完成 jlc-eda-xray-guard 的本地配置与自检：
1. 检查 Python 版本（>=3.10）并以可编辑模式安装（或配置 PYTHONPATH=src）；
2. 运行 `jlc-xray-guard doctor` 汇报官方 lceda-pro CLI 与可选 C++20 原生内核状态；
3. 运行 `python -m unittest discover -s tests -v`（Windows 用 `py -X utf8 -m unittest discover -s tests -v`）确认全部 60 项单测通过；
4. 用简洁表格输出环境状态与最常用的 6 条命令。
```

---

## 模板 2：给任意嘉立创工程做打板前「15 关全套体检 + 可视化交付」

> 将 `<工程路径>` 替换为 `.eprj3` 工程目录、`.eprj3` 文件、`.epcb2` 或 `.epro2` 路径。

```text
请严格遵循 AGENTS.md 的只读与退出码纪律，对嘉立创工程 `<工程路径>` 执行打板前全面体检，严禁猜测：
1. 运行 `jlc-xray-guard audit <路径> --json` 检查全部 15 道物理连通/净距/DFM/6-Hop 同构门禁；
2. 若工程包含原理图目录，运行 `jlc-xray-guard schdiff <路径> --json` 做离线原理图↔PCB 逐脚网表对账与冲突焊盘校验；
3. 运行 `jlc-xray-guard layout-check <路径> --json` 核查 L1 塑封体与 L2 纯黄框碰撞；
4. 若 `doctor` 显示已编译 C++20 内核，追加运行 `jlc-xray-guard native-audit <路径> --json`；若已装 lceda-pro，追加隔离运行 `jlc-xray-guard drc <路径> --json`（未装则如实标 UNKNOWN）；
5. 导出三份零外链离线可视化报告：
   - `jlc-xray-guard report <路径> -o out/report.html`（门禁交互体检 + 板厂阈值滑块）
   - `jlc-xray-guard view3d <路径> -o out/board3d.html`（3D 悬空栈层炸开 + 网络高亮）
   - `jlc-xray-guard bundle <路径> -o out/studio.html`（2D X-Ray 链路高亮 + 2×2 找茬 + 虚拟万用表）
6. 按「致命 ERROR（含 rule_id、毫米坐标、网络、根因、修改建议）→ WARN 告警 → SCH 对账结论 → 导出文件路径」结构化汇报。
```

---

## 模板 3：多通道 / 复用电路「0-DRC 隐藏错连」深度同构核查

```text
请运行 `jlc-xray-guard iso <工程路径> --json` 执行 G45 6-Hop 多路复用子图同构审计：
1. 汇报识别到的复用元件簇数量、总审计引脚数与一致率；
2. 逐条列出 `fatal` 差异（位号、引脚、网络、精确毫米坐标、缺失链路与多余链路）；
3. 不要擅自传 `--allow-diff` 掩盖差异：先区分「有意单路共享外设（如板载唯一 NTC）」与「真实错连/漏件/反接」，列清单确认后再决定是否豁免。
```

---

## 模板 4：按不同板厂工艺实时切换 DFM 与高压净距门槛

```text
请用 `jlc-xray-guard audit <工程路径> --via-annular 0.10 --via-wall 0.35 --edge-clearance 0.40 --min-trace-warn 0.15 --min-clearance 0.15 --power-clearance 0.25 --json` 按高可靠板厂标准重跑体检，对比默认 JLC 6 层基线新增的违例项，并导出 `out/strict_report.html` 供滑块核查。
```

---

## 模板 5：原理图后 P0 / P1 / P2 电气分级与分区布局评审（推荐强推理模型）

```text
请先阅读 AGENTS.md 与 `<工程路径>` 的 `extract` / `schdiff` 输出，在开始正式布线前做一次硬件架构级电气分级：
1. 将全板电路划分为 P0（开关电源热回路、大电流与 Kelvin 采样、晶振时钟、USB/差分高速链路、敏感模拟传感器）、P1（主控扇出、常规总线、板边接插件、星型供电）与 P2（LED、按键、低速指示）；
2. 对照对应主控/电源/接口芯片的数据手册 Layout 建议，列出可机检的距离与走线约束清单；
3. 按功能分区输出每一区的布局审稿意见，并结合 `jlc-xray-guard layout-check <路径> --json` 核对黄框与本体净距。
```

---

## 模板 6：30 秒复现本仓库全部 4 组公开脱敏基准工程

```text
请保持只读，依次运行命令行核验本仓库 `examples/` 下全部 4 套脱敏公开工程并汇总实测退出码、耗时与检出明细：
1. `jlc-xray-guard audit examples/buck_40v3a_module --json`（预期 PASS，exit 0）
2. `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` + `schdiff`（预期全 PASS，411/412 同构，841 脚 0 错网）
3. `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9 --json` + `schdiff`（预期 FAIL exit 2，精准抓出 `[25.4, 63.5]` 的 L1 90° 拐角、CH2 栅极 6-Hop 同构异常与 `R_GH2U.2` 跨文档错网）
4. `jlc-xray-guard audit examples/esc_single_40x40 --json`（预期 FAIL exit 2，检出真实旧板多类 DFM 缺陷）
并选其中一块生成 `out/report.html` 与 `out/board3d.html` 验证可视化流水线端到端可用。
```

---

## 模板 7：嘉立创 EDA v4.1 活体自动化 × `dsh` Computer Use 双通道协同

> 配合 `jlc-xray-guard do`、`tools/启动_dsh语音控嘉立创.ps1` 与 `DeepSeek Harness (dsh)` 使用。零基础安装 `dsh` 并开启电脑控制见 [DSH_COMPUTER_USE_PLAYBOOK.md](./DSH_COMPUTER_USE_PLAYBOOK.md)。

```text
请先阅读 AGENTS.md 与 docs/DSH_COMPUTER_USE_PLAYBOOK.md，用双通道模式协同审查嘉立创工程 `<工程路径>`：
1. 通道 A（离线底座 + 官方活体 API）：运行 `jlc-xray-guard do "跑一遍投板前总闸门检查" --project <工程路径> --json`，若检出缺陷自动执行画布红笔标错，并按需分屏对照原理图与 PCB；
2. 通道 B（Computer Use 桌面视觉协同）：严禁点击自动布局/自动布线，严禁鼠标盲拖细间距件；按 Ctrl+F 跳到关键问题位号放大核查，如需挪件一律在右侧属性面板键入精确毫米坐标，改后按 Shift+B 重建铺铜并保存；
3. 全部复核清零后，切到 2D 分区微距与 3D 预览截图汇报最终人工目检结论。
```

---

## 模板 8：布局布线卓越度审查与「不过关重头来」熔断决策

```text
请对嘉立创工程 `<工程路径>` 执行 `jlc-xray-guard quality <路径> --json` 布局布线卓越度审查（6 大维度：信号绕行倍率、点对点过孔纪律、内层参考面完整度、差分/晶振/开关环跨距、走线几何卫生度、布局拥挤度）：
1. 汇报总分、等级（S/A/B/C/D/F）、6 柱分项得分与每项结构性失败明细；
2. 严格执行「禁止局部修补烂布局布线」工程铁律：
   - 若判定 `REBUILD_FROM_ZERO`（`allow_local_patch = false`），严禁给出局部挪件或单线修补方案——保留已冻结的原理图，直接输出面向重头构建的架构根因修正清单（如主控旋转朝向、ESD 与接口直通轴线、内层参考地完整保护方案）；
   - 仅当判定 `EXCELLENT_PASS`（S/A 级且 0 结构硬伤）时，方可放行进入投板前最终核验。
```

---

## 模板 9：发厂前 4 项瑞士军刀精修（丝印 V2 / 排针贴标 / 地孔阵 / 零 DRC 沉金二次元痛板）

```text
请先确认 `<工程路径>` 已通过 `audit` 与 `quality`，然后按顺序执行发厂前精修收尾（所有操作均经原子命令组写入，支持单次 Ctrl+Z 撤销）：
1. 运行 `jlc-xray-guard finish silk <路径> --mode dense_minimal --live --json` 统一紧凑字高并清理高密 0402/0603 阻容丝印；
2. 运行 `jlc-xray-guard finish pin-labels <路径> --live --json` 为全部接插件/排针自动标注 `5V/G/TX/RX/DIO/CLK` 引脚丝印；
3. 运行 `jlc-xray-guard finish stitch-vias <路径> --pitch 4.0 --live --json` 沿板框与开阔 GND 铜皮补充零碰撞法拉第屏蔽过孔；
4. 运行 `jlc-xray-guard finish art <路径> --side bottom --preview out/enig_art_preview.png --live --json` 在背面安全区生成自动避让裸焊盘与安装孔的 4 色沉金痛板（或传 `--image <你的PNG>` 定制专属图案）；
5. 全部完成后执行 `jlc-xray-guard do "跑一遍投板前总闸门检查" --project <路径>` 核验官方原生 DRC 为 0 违例。
```
