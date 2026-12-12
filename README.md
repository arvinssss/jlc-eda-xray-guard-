# JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

> 面向 **嘉立创 EDA 专业版（EasyEDA Pro `v4.1.70+` / 实测 `v4.1.128`）** 的纯 Python 极速 PCB 物理与拓扑审板引擎、6-Hop 多路复用子图同构校验器与交互式 X-Ray 审板透视台。
>
> **纯 Python 零依赖**（标准库 + 原生 HTML5 Canvas，零插件/零 MCP 样板，说改就改）｜**毫秒级直读**（6 层 255 件高密板全套校验实测 **`233 ms`**）｜**只读隔离执行**（永不污染原工程）
>
> 参赛话题：`#嘉立创EDA AI生态热身赛`

---

## 1. 解决什么工程痛点

在多通道功率板（四合一电调、多相 VRM）、高密多层板及 AI 辅助改板流程中，仅依赖基础 EDA DRC 存在四类典型盲区：

1. **「0-DRC 却上电烧板」的跨通道拓扑错位**：四路复用电路中，某一路删错阻容、反接二极管或错连栅极网络，在网络表与间距上可能全部 0-DRC，传统人工比对极易漏检。
2. **几何制造隐患定位困难**：悬空 90° 直角折弯、锐角蚀刻陷阱（Acid Trap）分散在多层铜皮下，缺少面向 CI 与 AI 的机器可读精确坐标诊断单。
3. **打板前冷态审板缺少电路级交互视角**：仅看 2D 叠层难以直观核对复杂跨阻容信号链、冷态万用表通断/二极管压降预期与多路 2×2 同比例尺布局差异。
4. **AI Agent 改板稳定性过度依赖旗舰大模型**：若缺少下层确定性物理护栏与精确错误坐标反馈，普通模型在闭环改板中极易引入隐性回归。

**`jlc-eda-xray-guard`** 坚持 **纯 Python 直读文件 + CLI / SDK 优先** 的极简工程路线：**不套重型插件、不写死板 MCP 协议样板、不拉长学习与二次开发门槛**。纯 Python 源码清晰扁平、随时可改，毫秒级直读 `.eprj3` / `.epcb2` 真实底层图元，在 **0.01–0.25 秒**内输出精确到毫米坐标与引脚的诊断结果；既可直接 `import jlc_xray_guard` 嵌入任意脚本/C++ 加速模块，也可被任意 AI Agent 通过一行命令行零配置调用。

### 1.1 实测性能基线（单核纯 Python 3，零第三方依赖）

| 公开测试工程 | 规模（器件 / 焊盘 / 走线 / 过孔） | 全套 `audit` 实测耗时（解析 + 几何 + 6-Hop 同构） | 工程优势 |
| :--- | :--- | :---: | :--- |
| `examples/buck_40v3a_module` | 16 / 40 / 0 / 0（单面布局） | **`14.6 ms`** | 零弹窗、零协议握手 |
| `examples/esc_single_40x40` | 55 / 203 / 1,583 / 405（4 层） | **`62.4 ms`** | 毫秒级检出历史 90° 与锐角 |
| `examples/esc_4in1_6layer_65x65` | 255 / 860 / 2,348 / 1,026（6 层 3.1 MB） | **`233.1 ms`**（其中几何 `10.6 ms` + 412 脚同构 `15.9 ms`） | 比拉起客户端/插件桥接快 1–2 个数量级，且 0 上下文 Token 浪费 |

---

## 2. 系统架构

```mermaid
flowchart LR
    A[EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .epro2] --> B[epcb_parser<br/>V3日志重放与真几何提取]
    B --> C[rules_gate<br/>90°/锐角 + 7条DFM + 诊断JSON]
    B --> D[isomorphism<br/>6-Hop多路子图同构GED]
    B --> E[studio_server / bundler<br/>2D X-Ray · 虚拟万用表 · 2x2找茬]
    A --> F[lceda_bridge<br/>临时副本隔离 + 官方 lceda-pro --headless DRC]
    C --> G[Unified CLI & Python SDK<br/>jlc-xray-guard]
    D --> G
    F --> G
    E --> H[桌面 / 平板浏览器<br/>实时审板或离线单文件HTML]
    G --> I[工程师脚本 / CI 门禁 / 任意 AI Agent<br/>零配置直接终端调用]
```

详细架构与算法设计见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。

---

## 3. 核心能力一览

| 模块 | 核心功能 | 输出 / 契约 |
| :--- | :--- | :--- |
| **V3 格式解析 (`epcb_parser`)** | 无损重放 `.epcb2` / `.epro2` / `.eprj3` 日志文档（含墓碑删除与 `10-mil` 铺铜解码），提取 4 类内嵌文档（SYMBOL / DEVICE / FOOTPRINT / PCB）真几何与电气属性 | 标准化 `BoardData` JSON |
| **6-Hop 全链路同构门禁 (`iso`)** | 自动识别多路复用器件簇（如 `U_M1..4`、`U_DRV1..4`、`Q_1UH..4UH`），沿每个引脚跨无源件递归遍历至 6 跳，以多重集图编辑距离（GED）抓出任何单路阻容值、极性或连线偏差 | 退出码 `0 PASS / 2 FAIL` + 引脚级 Diff |
| **确定性几何审计 (`audit`)** | 10 条离线规则：几何 `GEOM-ORTHO-90` / `GEOM-ACUTE-TRAP` / `GEOM-NON-OCTILINEAR` / `GEOM-NARROW-TRACE` / `GEOM-VIA-ANNULAR-WALL` / `GEOM-EDGE-CLEARANCE` / `GEOM-VIA-IN-PAD`（R1 盘中孔禁令），拓扑 `TOPO-SAME-NET-OVERLAP` / `TOPO-DANGLING-STUB`（G43 悬空线头）与 `ISO-6HOP`；阈值按 JLC 6 层 1 oz 基线内置为模块常量，可用 CLI 按板厂工艺覆盖；合并输出 `schema_version: 1.0` 机器可读诊断单 | 人类可读摘要或 `--json` 精确坐标诊断 |
| **官方无头原生 DRC 桥接 (`drc`)** | 封装嘉立创官方 `lceda-pro`（`v4.1.70+`）无头会话，**强制复制工程至 `%TEMP%` 隔离运行**，绝不修改用户原工程；杜绝“未检测到客户端却误报通过” | 退出码 `0 PASS / 2 FAIL / 4 UNKNOWN` |
| **PCB X-Ray 审板透视台 (`studio` / `bundle`)** | 零依赖 Web 审板台，支持 5 大审板模式（按芯片逐脚 / 2×2 同比例尺复用找茬 / 测试向量 / 网络 / BOM）、单步水流透视、节点矩阵虚拟数字万用表、局域网扫码协同及离线单文件 HTML 导出 | 浏览器实时交互或离线 `.audit.html` |
| **Python SDK（直接导入）** | `from jlc_xray_guard import extract_from_path, run_board_audit, verify_isomorphism`；无死板插件框架束缚，加规则、接 C++ 扩展、改输出格式随改随跑 | 纯 Python 字典 / JSON |

---

## 4. 环境要求与 60 秒快速上手

### 4.1 环境要求
- **Python 3.10 及以上**（无需安装任何第三方 pip 依赖）
- **可选（仅 `drc` 命令需要）**：[嘉立创 EDA 专业版桌面客户端](https://lceda.cn/page/download) `v4.1.70` 及以上（本仓库已在 `v4.1.128` 实测验证；离线解析、`audit`、`iso`、`studio`、`bundle` 均无需安装客户端即可独立运行）

### 4.2 安装方式

```bash
git clone <your-repo-url>
cd jlc-eda-xray-guard
pip install -e .
```

如希望免安装直接运行（Windows PowerShell 示例）：

```powershell
$env:PYTHONPATH = "$PWD\src"
py -X utf8 -m jlc_xray_guard --help
```

Linux / macOS：

```bash
PYTHONPATH=src python3 -m jlc_xray_guard --help
```

---

## 5. 命令行参考（CLI Reference）

统一退出码契约（适用于 CI/CD 流水线与 AI Agent 自动化判断）：
- **`0` (`PASS`)**：命令成功执行且无 `ERROR` 级违规；
- **`2` (`FAIL`)**：检出几何、同构或原生 DRC 违规；
- **`4` (`UNKNOWN`)**：官方 `lceda-pro` 客户端缺失、桥接异常或检查超时（绝不伪装通过）。

| 命令 | 用途 | 示例 |
| :--- | :--- | :--- |
| `jlc-xray-guard audit <path>` | 运行离线几何 + DFM + 6-Hop 同构综合审计 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` |
| `jlc-xray-guard audit <path> --via-annular ...` | 按板厂工艺覆盖 DFM 阈值（`--min-trace-warn` / `--min-trace-error` / `--via-annular` / `--via-wall` / `--edge-clearance` / `--same-net-overlap` / `--snap-eps`，单位 mm） | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --via-annular 0.09 --edge-clearance 0.25` |
| `jlc-xray-guard iso <path>` | 单独运行 6-Hop 多路复用同构门禁 | `jlc-xray-guard iso examples/fault_injection_demo --allow-diff U_M*.9` |
| `jlc-xray-guard drc <eprj3>` | 在临时副本上运行官方 `lceda-pro --headless` 原生 DRC | `jlc-xray-guard drc examples/buck_40v3a_module --json` |
| `jlc-xray-guard extract <path>` | 提取工程拓扑与几何摘要或完整 JSON | `jlc-xray-guard extract examples/buck_40v3a_module -o out/board.json` |
| `jlc-xray-guard studio` | 启动交互式 PCB X-Ray 审板 Web 服务 | `jlc-xray-guard studio --root examples --port 8765` |
| `jlc-xray-guard bundle <path> -o <html >` | 导出零依赖单文件离线交互审板 HTML | `jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/esc.audit.html` |
| `jlc-xray-guard doctor` | 诊断官方 `lceda-pro` 客户端版本与桥接状态 | `jlc-xray-guard doctor` |

完整操作指南、虚拟万用表使用方法及排障手册请查阅 [docs/USAGE.md](./docs/USAGE.md)。

---

## 6. 可运行测试案例（4 组公开脱敏工程 · 含正常与异常场景）

仓库 `examples/` 目录内置 4 套已完成个人标识脱敏的真实 `.eprj3` 工程，所有命令均可在克隆仓库后直接复现：

### 案例 1：轻量化同步降压模块（正常入门基线）
```bash
jlc-xray-guard audit examples/buck_40v3a_module
```
**预期结果（退出码 `0`）**：
```text
JLC X-Ray Guard Audit | Board: buck_40v3a_module (27.0x18.4 mm, 1 layers)
  Components: 16 | Pads: 40 | Nets: 8 | Lines: 0 | Vias: 0
  Errors: 0 (90-deg=0, iso-fatal=0) | Warnings: 0 | Iso groups: 0 (0/0 pins identical, 0 waived)
AUDIT_PASS = True
```

### 案例 2：6 层四合一电调（高密量产正例 · 412 脚 6-Hop 同构全通过）
```bash
jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9
```
**预期结果（退出码 `0`）**：
```text
JLC X-Ray Guard Audit | Board: esc_4in1_6layer_65x65 (65.0x65.0 mm, 6 layers)
  Components: 255 | Pads: 860 | Nets: 161 | Lines: 2348 | Vias: 1026
  Errors: 0 (90-deg=0, iso-fatal=0) | Warnings: 0 | Iso groups: 14 (411/412 pins identical, 1 waived)
AUDIT_PASS = True
```
> 说明：`--allow-diff U_M*.9` 显式豁免单板共享温度传感器引脚（仅 CH1 接入板载 NTC，属于有意识设计差异）。

### 案例 3：异常故障注入板（负例精准拦截 · 90° 折弯 + CH2 栅极错连）
可通过 `python tools/generate_faulty_fixture.py` 随时重新生成该故障板，运行审计：
```bash
jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9
```
**预期结果（退出码 `2`）**：
```text
JLC X-Ray Guard Audit | Board: fault_injection_demo (65.0x65.0 mm, 6 layers)
  Components: 255 | Pads: 860 | Nets: 161 | Lines: 2350 | Vias: 1026
  Errors: 27 (90-deg=1, iso-fatal=26) | Warnings: 0 | Iso groups: 14 (385/412 pins identical, 1 waived)
  [ERROR] GEOM-ORTHO-90 @ [25.4, 63.5] | Free-standing 90.0° orthogonal trace bend on L1_Top (net M2_GH_U).
  [ERROR] ISO-6HOP @ [62.9444, 72.815] | Multi-channel isomorphism mismatch on Q_2UH.4 (G), net=M2_GH_U, GED=1.
  ...
AUDIT_PASS = False
```

### 案例 4：旧版单路 40×40 电调（真实历史板卡几何瑕疵检出）
```bash
jlc-xray-guard audit examples/esc_single_40x40
```
**预期结果（退出码 `2`）**：在 `L3_Inner2` 地网络精准检出 `2` 处游离 90° 直角折弯与 `6` 处锐角铜皮连接告警，并给出精确毫米坐标。

### 运行自动化单元测试套件
```bash
python -m unittest discover -s tests -v
```

---

## 7. 直接 Python 二次开发与 AI 提示词（零门槛 · 说改就改）

### 7.1 三行 Python 直接调用（无插件/协议束缚）
想加自己的规则或接入 C++ 算子？直接 `import` 即可，改完代码 0.2 秒实测：

```python
from jlc_xray_guard import extract_from_path, run_board_audit

board = extract_from_path("examples/esc_4in1_6layer_65x65")
report = run_board_audit("examples/esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
print(report["pass"], report["summary"])
```

### 7.2 交给 AI Agent 直接跑（直接终端 CLI，零配置、最快最准）
主流 AI Coding Agent（Claude Code / Antigravity / Codex / Cursor / QwenCode / Trae）均具备终端执行与写脚本能力，直接配合 [skill/SKILL.md](./skill/SKILL.md) 跑本地 CLI（延迟 `~230 ms`，0 配置、0 Schema Token 浪费）：

- **给自己的板子做打板前全面体检**：
  > `请直接运行终端命令 jlc-xray-guard audit <工程路径> --json 对我的板子做毫秒级只读体检；若本机已装 lceda-pro 再用 jlc-xray-guard drc <工程路径> --json 隔离核验原生 DRC，并导出离线审板报告 out/review.audit.html，最后按 ERROR（含毫米坐标与修改建议）/ WARN / 通过项 汇报。`
- **极速闭环自动修错**：
  > `请遵循 skill/SKILL.md：直接跑 jlc-xray-guard audit <工程路径> --json 拿到所有 ERROR 坐标，定点修复后立刻重跑本地 audit（~0.2 秒反馈），直到 0 ERROR 后再跑一次 jlc-xray-guard drc 盖章签字。`
- **30 秒体验本仓库 4 组正负测试用例（评审专用）**：
  > `请只读通过命令行运行本仓库 examples/ 下的 4 套测试工程（buck_40v3a_module、esc_4in1_6layer_65x65、fault_injection_demo、esc_single_40x40），汇总实测退出码、耗时与关键诊断，并解释案例 3 中被拦截的隐藏硬件缺陷。`

完整 6 套场景提示词见 [docs/PROMPTS.md](./docs/PROMPTS.md)，多模型厂商兼容性复现记录模板见 [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md)。

---

## 8. 目标验收对照表

| 编号 | 核心验收目标 | 验证命令 | 预期结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 无损解析 `.eprj3` / `.epcb2` 工程，跨机零硬编码路径 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 准确输出 255 件 / 860 焊盘 / 161 网 / 6 层元数据，退出码 `0` | ✅ 已实测 |
| T2 | 正常高密 6 层板几何 + 6-Hop 同构门禁零误报通过 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9` | `Errors: 0 / Warnings: 0 / 411/412 identical`，退出码 `0` | ✅ 已实测 |
| T3 | 故障注入板准确拦截几何直角与多路同构破坏 | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 精准检出 `GEOM-ORTHO-90 @ [25.4, 63.5]` 与 CH2 `ISO-6HOP`，退出码 `2` | ✅ 已实测 |
| T4 | 导出零依赖离线单文件交互式 X-Ray 审板 HTML | `jlc-xray-guard bundle examples/buck_40v3a_module -o out/buck.audit.html` | 生成可双击打开的单文件 HTML（含虚拟万用表与链路水流），退出码 `0` | ✅ 已实测 |
| T5 | 对接官方 `lceda-pro` CLI 探活与临时隔离无头 DRC | `jlc-xray-guard doctor` / `jlc-xray-guard drc <eprj3>` | 准确识别官方客户端版本与状态；缺失客户端时返回 `4 UNKNOWN` | ✅ 已实测 |
| T6 | 纯 Python SDK 直接导入与全套自动化集成测试 | `python -m unittest discover -s tests -v` | 9 项单元与集成测试全绿（实测 `~1.3s`） | ✅ 已实测 |

---

## 9. 开源协议与免责说明

- 本项目基于 [MIT License](./LICENSE) 开源。
- 工具提供的离线几何校验、6-Hop 同构检查与虚拟万用表均为辅助工程审计手段；**生产发厂前仍须以嘉立创 EDA 原生 DRC 及打样实测结果为准**。
