# JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

<p align="center">
  <a href="https://arvinssss.github.io/jlc-eda-xray-guard-/"><img src="https://img.shields.io/badge/Live%20Demo-在线体验%20X--Ray%20审板台-EC4899?style=for-the-badge" alt="Live X-Ray Studio Demo" /></a>
  <img src="https://img.shields.io/badge/C%2B%2B20-AVX--512%20SIMD%20Turbo%20(7.2k%20LOC)-F97316?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++20 AVX-512 Turbo" />
  <img src="https://img.shields.io/badge/Python-3.10%2B%20%7C%20Zero%20Deps-38BDF8?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ Zero Deps" />
  <img src="https://img.shields.io/badge/EasyEDA%20Pro-v4.1.70%2B%20(v4.1.128%20Verified)-10B981?style=for-the-badge" alt="EasyEDA Pro v4.1.128" />
  <img src="https://img.shields.io/badge/Tests-38%2F38%20Passing-22C55E?style=for-the-badge" alt="38/38 Passing" />
  <img src="https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge" alt="MIT License" />
</p>

> 面向 **嘉立创 EDA 专业版（EasyEDA Pro `v4.1.70+` / 实测 `v4.1.128`）** 的 **Python + C++20 AVX-512 双引擎** PCB 物理与拓扑审板系统、**6-Hop 同类链路同构门禁**、**离线原理图↔PCB 逐脚网表对账（`schdiff`）**、**领域特化布局/布线加速内核**与**交互式 X-Ray 链路高亮审板台**。
>
> **纯 Python 零第三方依赖开箱即用**（标准库 + 原生 HTML5 Canvas，零插件/零 MCP 样板）｜**可选 C++20 AVX-512 特化加速内核**（**7,207 行手写 SIMD C++20**，6 层 255 件连续全板间距审计 **`3.45 ms`** + 4 平面形态学铜颈审计 **`8.71 ms`**，**绝不依赖 Freerouting**）｜**只读隔离执行**（永不污染原工程）
>
> **免安装四合一在线交互演示台（GitHub Pages · 纯浏览器本地运行 · 0 后端 · 0 外链）**：
> 👉 **[打开四合一审板驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** ｜ [🔬 2D 黄金板审板台 (`#golden`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#golden) ｜ [🚨 0-DRC 故障拦截实战 (`#faulty`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#faulty) ｜ [🧊 3D 悬空实板电流动画 (`#3d`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#3d) ｜ [📊 10关体检 & C++20 交互看板 (`#report`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#report)
>
> 支持直接查看 6 层 255 器件实板**同类链路高亮 / 逐脚过关打卡 / 2×2 复用找茬 / 3D Z轴炸开大电流穿层动画 / 板厂阈值滑块实时翻转 / 拖入本地 `.epcb2` / `.epro2` 零上传离线审板**。
>
> 参赛话题：`#嘉立创EDA AI生态热身赛`

<p align="center">
  <img src="./docs/assets/hero_xray_chain_highlight.png" alt="JLC EDA X-Ray Guard — 6层255器件实板透视、同类链路4通道高亮与故障红框精确拦截" width="100%" />
</p>

---

## 1. 三大核心审板能力：同类链路 · 过关门禁 · 链路高亮

在多通道功率板（四合一电调、多相 VRM）、高密多层板及 AI 辅助改板流程中，仅靠传统 EDA 基础 DRC 极易放过**「0-DRC 却上电炸管」**的隐蔽缺陷。`jlc-eda-xray-guard` 将 **离线确定性硬门禁** 与 **浏览器 X-Ray 交互透视** 融为一体：

| 审查维度 | 传统 EDA 原生 DRC | 人工 2D 逐层核查 | **JLC EDA X-Ray Guard** |
| :--- | :---: | :---: | :--- |
| **同类链路 6-Hop 同构比对（G45）** | ❌ 不支持（单路错连依然 0-DRC） | ⚠️ 极易漏看阻容值/极性/换层 | ✅ **16 ms 穿透 6 跳无源件，GED=1 秒级定位** |
| **全流程硬门禁过关体系（10 关）** | ⚠️ 偏重间距/飞线，缺走线美学与 R1/G43 | ❌ 无法量化复现 | ✅ **10 条离线硬规则 + CLI 工艺阈值覆盖 + 统一退出码** |
| **交互式链路高亮 & 逐脚过关打卡** | ❌ 无跨阻容信号链追踪 | ❌ 逐脚翻找效率低 | ✅ **跨层点亮 4 路同类链条 + 逐脚过关打卡 + 水流脉冲** |
| **2×2 同比例尺复用找茬** | ❌ 无分屏锁视角对比 | ❌ 来回拖拽极易看花眼 | ✅ **四通道同步缩放锁视角，极性/丝印错位一眼可见** |
| **冷态虚拟数字万用表（DMM）** | ❌ 无电路级节点求解 | ⚠️ 须打板贴片后实测 | ✅ **打板前离线节点矩阵求解通断/阻值/二极管压降** |
| **原理图 ↔ PCB 逐脚网表对账（schdiff）** | ❌ 无跨文档对账（改图后漏同步难发现） | ⚠️ 百脚级逐脚人工比对不可行 | ✅ **`.esch2` 只读解析 + 并查集网络传播，841 脚 0 误报，约 `0.5 s`** |
| **执行速度与 AI Agent 闭环成本** | 🐢 启动/重载需 `3–10 s` | 🐢 小时级 | ⚡ **`11–317 ms` 纯 Python 离线直读，0 Token 浪费** |

---

## 2. 同类链路穿透与 5 大 X-Ray 交互审板模式

<p align="center">
  <img src="./docs/assets/chain_isomorphism_flow.png" alt="6-Hop 同类链路穿透比对与交互式 X-Ray 审板台五大核心能力" width="100%" />
</p>

- **同类链路高亮（Peer-Channel Chain Highlight）**：自动聚类复用器件簇（如 `U_M1..4`、`U_DRV1..4`、`Q_1UH..4UH`、`R_GH*U`、`D_BS*`、`J_SWD1..4`），点击任意引脚即同步高亮四路同类链路，沿阻容/二极管/MOS 递归穿透至多 6 跳，以多重集图编辑距离（GED）精准抓出单路错连、错值或极性反接。
- **逐脚过关打卡（Interactive Pin-by-Pin Review）**：在 `studio` 或导出的单文件离线 `.audit.html` 中，按芯片逐引脚审核标记「过关 / 存疑 / 缺陷」，配合 2×2 四分屏复用找茬、水流脉冲动画与虚拟万用表，完成发厂前零死角冷态终审。

---

## 3. 10 关离线硬门禁过关全景看板 & 实测性能

<p align="center">
  <img src="./docs/assets/audit_gate_dashboard.png" alt="10 关离线硬门禁过关全景矩阵与单核纯 Python 毫秒级耗时拆解" width="100%" />
</p>

### 3.1 10 道离线硬门禁规则清单（默认 JLC 6 层 1 oz 基线，CLI 可按板厂覆盖）

| # | 规则 ID | 分类 | 级别 | 判据与默认阈值 | CLI 覆盖参数 |
| :-: | :--- | :---: | :---: | :--- | :--- |
| 1 | `GEOM-ORTHO-90` | 几何 | `ERROR` | 游离双段 90° 拐角（含 H+V 与 45+45 尖峰，自动豁免焊盘/过孔/铜条锚点与合法八方向 Y/T 分叉） | — |
| 2 | `GEOM-ACUTE-TRAP` | 几何 | `WARN` | `< 78°` 锐角铜皮交汇（酸蚀陷阱风险） | — |
| 3 | `GEOM-NON-OCTILINEAR` | 几何 | `ERROR` | 非 `0° / 45° / 90°` 走线（内置 `5 µm` 浮点轴向吸附，消除假阳性） | `--snap-eps` |
| 4 | `GEOM-NARROW-TRACE` | DFM | `W / E` | 线宽 `< 0.127 mm`（`WARN`）/ `< 0.090 mm`（`ERROR`） | `--min-trace-warn` / `--min-trace-error` |
| 5 | `TOPO-SAME-NET-OVERLAP` | 拓扑 | `WARN` | 同层同网共线重复叠线 `> 0.020 mm` | `--same-net-overlap` |
| 6 | `TOPO-DANGLING-STUB` | 拓扑 | `WARN` | G43 悬空死端线头（严格校验同网焊盘/过孔/铜皮与线段 T 接入射） | — |
| 7 | `GEOM-VIA-ANNULAR-WALL` | DFM | `ERROR` | 过孔单边环宽 `< 0.075 mm` 或邻孔钻孔壁距 `< 0.300 mm` | `--via-annular` / `--via-wall` |
| 8 | `GEOM-EDGE-CLEARANCE` | DFM | `ERROR` | 走线 / 过孔 / 旋转焊盘到板框净距 `< 0.300 mm`（2 mm 分桶 + 四端点精确距离） | `--edge-clearance` |
| 9 | `GEOM-VIA-IN-PAD` | DFM | `ERROR` | R1 盘中孔禁令：短边 `≤ 0.60 mm` 且面积 `< 1.80 mm²` 焊盘禁打裸过孔（防吸锡虚焊） | — |
| 10 | `ISO-6HOP` | 拓扑 | `ERROR` | G45 6-Hop 多路复用全链路中间器件同构证明（`FATAL GED > 0` 立即阻断） | `--allow-diff` / `--depth` |

### 3.2 C++20 AVX-512 特化加速内核（`native/` · 7,207 行 C++20 · 零 Freerouting）

除了开箱即用的零依赖纯 Python 内核外，仓库内置两套针对 PCB 物理几何深度特化的 **C++20 AVX-512 SIMD 计算内核**（通过标准库 `ctypes` 零拷贝扁平 C ABI 直连，无需 Cython / pybind11）：

| C++20 特化引擎 | 代码规模 | 核心算法与硬件特化 | 6 层 255 件实板实测性能 |
| :--- | :---: | :--- | :--- |
| **[`native/pcb_turbo.cpp`](./native/pcb_turbo.cpp)** | `5,040 行` | 8 路 AVX-512 (`__m512d`) 连续双精度间距审计 + 4 线程 `0.10 mm` 4 平面形态学铜颈预审 (`tb_audit_pours`) + BMI1 `RadixHeap32` O(1) 分支消除模板 A\* + 八方向连续 Push-and-Shove 推挤松弛 | 全板连续间距与连通审计 **`3.45 ms`**（`0` 违例，`min_wall=0.3296 mm`）<br/>4 平面形态学铜颈审计 **`8.71 ms`**（合计 **`12.16 ms`**） |
| **[`native/pcb_placer_turbo.cpp`](./native/pcb_placer_turbo.cpp)** | `2,167 行` | 16 路 AVX-512 Liang-Barsky 功率障壁向量化 + `50 ns` 几何前置早拒门 + Top↔Bottom 翻面/原子互换多线程模拟退火 + `96 µs` 合法化器 + 32×32 RUDY 拥塞图 | 50,000 次全冲突扫描 **`0.772 ms`**（**`~6,480 万次/秒`**） |

一键本地编译（Windows Clang / MinGW GCC，不编时纯 Python 全功能自动独立运行）：

```powershell
py -X utf8 native/build.py
```

详见 [native/README.md](./native/README.md)。

---

## 4. 系统架构（读 / 写双轨解耦）

```mermaid
flowchart LR
    A[EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .esch2] --> B[epcb_parser<br/>V3日志重放 · 底层镜像校准 · 真几何]
    A --> S[esch_parser<br/>.esch2 多文档分节 · DSU网表传播]
    B --> C[rules_gate<br/>10条离线DFM/几何硬门禁 + 阈值覆盖]
    B --> N[native C++20 AVX-512<br/>3.45ms连续间距 · 8.71ms铜颈 · 推挤/布局求解]
    B --> D[isomorphism<br/>G45 6-Hop 同类链路同构 GED]
    B --> SD[sch_diff<br/>SCH vs PCB 逐脚网表双向对账]
    S --> SD
    B --> E[studio_server / bundler<br/>同类链路高亮 · 过关打卡 · 2x2找茬 · 虚拟DMM]
    A --> F[lceda_bridge<br/>%TEMP% 隔离副本 + 官方 lceda-pro --headless DRC]
    P[fc_catalog / fc_planner<br/>红黑榜选料 + 43脚0冲突引脚规划] --> G
    C --> G[Unified CLI & Python SDK<br/>jlc-xray-guard]
    D --> G
    SD --> G
    F --> G
    E --> H[桌面 / 平板浏览器 / GitHub Pages<br/>零安装在线审板或离线单文件 HTML]
    G --> I[工程师脚本 / CI 门禁 / 任意 AI Agent<br/>零配置毫秒级终端调用]
```

详细架构、算法复杂度与数据结构见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。

---

## 5. 环境要求与 60 秒快速上手

### 5.1 环境要求
- **Python 3.10 及以上**（无需安装任何第三方 pip 依赖）
- **可选（仅 `drc` 命令需要）**：[嘉立创 EDA 专业版桌面客户端](https://lceda.cn/page/download) `v4.1.70` 及以上（本仓库已在 `v4.1.128` 实测验证；离线解析、`audit`、`iso`、`plan`、`studio`、`bundle` 均无需安装客户端即可独立运行）

### 5.2 安装方式

```bash
git clone https://github.com/arvinssss/jlc-eda-xray-guard-.git
cd jlc-eda-xray-guard-
pip install -e .
```

免安装直接运行（Windows PowerShell）：

```powershell
$env:PYTHONPATH = "$PWD\src"
py -X utf8 -m jlc_xray_guard --help
```

Linux / macOS：

```bash
PYTHONPATH=src python3 -m jlc_xray_guard --help
```

---

## 6. 命令行参考（CLI Reference）

统一退出码契约（面向 CI/CD 与 AI Agent 自动化闭环）：
- **`0` (`PASS`)**：命令成功执行且无 `ERROR` 级违规；
- **`2` (`FAIL`)**：检出几何、DFM、同类链路同构、引脚冲突或原生 DRC 违规；
- **`4` (`UNKNOWN`)**：官方 `lceda-pro` 客户端缺失、桥接异常或检查超时（绝不伪装通过）。

| 命令 | 用途 | 示例 |
| :--- | :--- | :--- |
| `jlc-xray-guard audit <path>` | 运行 10 关离线几何 + DFM + 6-Hop 同构综合审计 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` |
| `jlc-xray-guard audit <path> --via-annular ...` | 按板厂工艺实时覆盖 7 项 DFM 阈值（单位 mm） | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --via-annular 0.09 --edge-clearance 0.25` |
| `jlc-xray-guard iso <path>` | 单独运行 G45 6-Hop 同类链路同构门禁 | `jlc-xray-guard iso examples/fault_injection_demo --allow-diff U_M*.9` |
| `jlc-xray-guard schdiff <eprj3>` | 原理图 `.esch2` 与 PCB 逐脚网表对账（多件/少件/错网/未同步网，纯离线） | `jlc-xray-guard schdiff examples/esc_4in1_6layer_65x65 --json` |
| `jlc-xray-guard native-audit <path>` | 运行可选 C++20 全板连续间距 + 4 平面形态学铜颈审计（未编译返回 exit 4） | `jlc-xray-guard native-audit examples/esc_4in1_6layer_65x65 --json` |
| `jlc-xray-guard report <path> -o <html >` | 任意板卡一键生成零外链交互式 10 关 + 阈值滑块 + SCH 对账 HTML 报告 | `jlc-xray-guard report examples/esc_4in1_6layer_65x65 -o out/report.html` |
| `jlc-xray-guard view3d <path> -o <html >` | 任意板卡一键生成零外链 3D 悬空栈层炸开 + 网络高亮 HTML 透视仪 | `jlc-xray-guard view3d examples/esc_4in1_6layer_65x65 -o out/board3d.html` |
| `jlc-xray-guard drc <eprj3>` | 在 `%TEMP%` 隔离副本上运行官方 `lceda-pro --headless` 原生 DRC | `jlc-xray-guard drc examples/buck_40v3a_module --json` |
| `jlc-xray-guard studio` | 启动交互式 2D X-Ray 审板台（同类链路高亮 / 逐脚过关 / 虚拟万用表） | `jlc-xray-guard studio --root examples --port 8765` |
| `jlc-xray-guard bundle <path> -o <html >` | 导出零依赖单文件离线交互 2D X-Ray 审板 HTML（双击即用） | `jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/esc.audit.html` |
| `jlc-xray-guard plan` | 飞控红黑榜选料顾问与 STM32F405 43 脚零冲突架构规划 | `jlc-xray-guard plan --catalog` / `jlc-xray-guard plan --json` |
| `jlc-xray-guard extract <path>` | 提取工程拓扑、底层焊盘精准坐标与几何 JSON | `jlc-xray-guard extract examples/buck_40v3a_module -o out/board.json` |
| `jlc-xray-guard doctor` | 诊断官方 `lceda-pro` CLI 与 C++20 原生加速内核就绪状态 | `jlc-xray-guard doctor` |

完整操作指南、交互式审板台与虚拟万用表手册请查阅 [docs/USAGE.md](./docs/USAGE.md)。

---

## 7. 可运行测试案例（4 组公开脱敏真实 `.eprj3` 工程）

仓库 `examples/` 目录内置 4 套零隐私脱敏的真实工程，克隆后即可直接复现：

### 案例 1：轻量化同步降压模块（正常基线）
```bash
jlc-xray-guard audit examples/buck_40v3a_module
```
**实测输出（退出码 `0`，耗时 `~12 ms`）**：
```text
JLC X-Ray Guard Audit | Board: buck_40v3a_module (27.0x18.4 mm, 1 layers)
  Components: 16 | Pads: 40 | Nets: 8 | Lines: 0 | Vias: 0
  Errors: 0 (90-deg=0, iso-fatal=0) | Warnings: 0 | Iso groups: 0 (0/0 pins identical, 0 waived)
  DFM: non-octilinear=0 narrow-trace=0 same-net-overlap=0 dangling=0 via-annular-wall=0 edge=0 via-in-pad=0
AUDIT_PASS = True
```

### 案例 2：6 层四合一电调（量产黄金正例 · 10 关全过 + 412 脚同构）
```bash
jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9
```
**实测输出（退出码 `0`，耗时 `~300 ms`）**：
```text
JLC X-Ray Guard Audit | Board: esc_4in1_6layer_65x65 (65.0x65.0 mm, 6 layers)
  Components: 255 | Pads: 860 | Nets: 161 | Lines: 2348 | Vias: 1026
  Errors: 0 (90-deg=0, iso-fatal=0) | Warnings: 0 | Iso groups: 14 (411/412 pins identical, 1 waived)
  DFM: non-octilinear=0 narrow-trace=0 same-net-overlap=0 dangling=0 via-annular-wall=0 edge=0 via-in-pad=0
AUDIT_PASS = True
```
> `--allow-diff U_M*.9` 显式豁免单板共享 NTC 测温引脚（仅 CH1 接入，属有意识设计差异）。

### 案例 3：异常故障注入板（精准拦截 CH2 栅极错连 + 90° 拐角）
```bash
jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9
```
**实测输出（退出码 `2`）**：
```text
JLC X-Ray Guard Audit | Board: fault_injection_demo (65.0x65.0 mm, 6 layers)
  Errors: 27 (90-deg=1, iso-fatal=26) | Warnings: 3 | Iso groups: 14 (385/412 pins identical, 1 waived)
  [ERROR] GEOM-ORTHO-90 @ [25.4, 63.5] | Free-standing 90.0° orthogonal trace bend on L1_Top (net M2_GH_U).
  [ERROR] ISO-6HOP @ [62.9444, 72.815] | Multi-channel isomorphism mismatch on Q_2UH.4 (G), net=M2_GH_U, GED=1.
AUDIT_PASS = False
```

### 案例 4：历史 40×40 单路电调（真实老板卡多类 DFM 召回验证）
```bash
jlc-xray-guard audit examples/esc_single_40x40
```
**实测输出（退出码 `2`）**：真实检出 `2× GEOM-ORTHO-90`、`6× GEOM-ACUTE-TRAP`、`135× GEOM-NON-OCTILINEAR`、`83× GEOM-NARROW-TRACE (<0.127 mm)`、`4× TOPO-DANGLING-STUB` 与 `18× GEOM-VIA-IN-PAD`（窄 Source 引脚裸打孔吸锡风险）。

### 运行完整自动化测试套件
```bash
python -m unittest discover -s tests -v
```

---

## 8. 直接 Python 二次开发与 AI 提示词（零门槛 · 说改就改）

### 8.1 三行 Python 直接调用
```python
from jlc_xray_guard import extract_from_path, run_board_audit

board = extract_from_path("examples/esc_4in1_6layer_65x65")
report = run_board_audit("examples/esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
print(report["pass"], report["summary"])
```

### 8.2 交给任意 AI Agent 直接跑（模型无关 · 零配置终端 CLI）
仓库根目录内置跨模型标准 **[AGENTS.md](./AGENTS.md)** 与 **[skill/SKILL.md](./skill/SKILL.md)**，主流 AI Coding Agent（Claude Code / Codex / Cursor / DeepSeek / Qwen / Trae / OpenCode / Antigravity）克隆即可直接调用全部 12 条 CLI 命令，无需 MCP 或插件：

- **打板前全量体检 + 离线交互审板报告**：
  > `请运行 jlc-xray-guard audit <工程路径> --json 对板子做 10 关毫秒级离线体检；若本机已装 lceda-pro 再跑 jlc-xray-guard drc <工程路径> --json 隔离验证原生 DRC，并导出 out/review.audit.html，最后按 ERROR（含毫米坐标与修复建议）/ WARN / 过关项汇报。`
- **30 秒复现全部 4 组正负测试用例（评委专用）**：
  > `请只读运行 examples/ 下全部 4 套工程并汇总退出码、耗时与 10 关诊断矩阵，重点解释案例 3 中 R_GH2U.2 误接 GND 如何被 6-Hop 同类链路同构门禁精准拦截。`

完整 6 套场景提示词见 [docs/PROMPTS.md](./docs/PROMPTS.md)，多模型厂商横向复现记录模板见 [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md)。

---

## 9. 目标验收对照表

| 编号 | 核心验收目标 | 验证命令 | 预期结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 无损解析 `.eprj3` / `.epcb2` 含底层镜像旋转精确校准 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 255 件 / 860 焊盘 / 161 网 / 6 层，底层 16/16 `J_SWD` 焊盘 `0.000 mm` 吻合 | ✅ 已实测 |
| T2 | 6 层高密黄金板 10 关离线硬门禁 + 6-Hop 同构零误报通过 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9` | `Errors: 0 / Warnings: 0 / 411/412 identical`，`< 500 ms`，退出码 `0` | ✅ 已实测 |
| T3 | 故障注入板与旧板卡 10 关规则全召回精准拦截 | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 拦截 `GEOM-ORTHO-90` + `ISO-6HOP`；故障生成器 7/7 新增 DFM 100% 召回 | ✅ 已实测 |
| T4 | 导出零依赖离线单文件交互式 X-Ray 审板 HTML | `jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/esc.audit.html` | 双击即用：同类链路高亮 + 逐脚过关打卡 + 2×2 找茬 + 水流脉冲 + 虚拟万用表 | ✅ 已实测 |
| T5 | 对接官方 `lceda-pro` CLI 探活与 `%TEMP%` 隔离无头原生 DRC | `jlc-xray-guard doctor` / `jlc-xray-guard drc <eprj3>` | 识别官方客户端版本与桥接状态；缺失客户端严格返回 `4 UNKNOWN` | ✅ 已实测 |
| T6 | 飞控红黑榜选料规划 + 全套自动化单元测试（含跨平台 C++20、`report`/`view3d`/`native-audit`） | `python -m unittest discover -s tests -v` | 38 项单元与集成回归测试全绿（含 CLI 阈值覆盖、墓碑重放、性能红线、通用报告/3D 与 C++20 实测） | ✅ 已实测 |
| T7 | 原理图 `.esch2` 只读解析 + SCH vs PCB 逐脚对账 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` | 黄金板 841 脚 0 误报；故障板精确命中 `R_GH2U.2`（`M2_GH_U` vs `GND`），全流程 `< 800 ms` | ✅ 已实测 |

---

## 10. 开源协议与免责说明

- 本项目基于 [MIT License](./LICENSE) 开源。
- 工具提供的离线几何/DFM 校验、6-Hop 同类链路同构审查与虚拟万用表均为辅助工程审计手段；**生产发厂前仍须以嘉立创 EDA 原生 DRC 及打样实测结果为准**。
