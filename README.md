<div align="center">

# 🔬 JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

### **嘉立创 EDA 专业版全链路 PCB 透视、多物理场实算与发厂前硬门禁引擎**
**高端电源 · 单片机/FPGA · 多串 BMS · 工业采集 · 功率驱控通用 —— 把「0-DRC 却上电翻车」扼杀在打板之前。**

<p>
  <a href="https://arvinssss.github.io/jlc-eda-xray-guard-/"><img src="https://img.shields.io/badge/Live%20Demo-五合一在线审板与仿真台-EC4899?style=for-the-badge" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20核心零依赖-38BDF8?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ Zero Deps" />
  <img src="https://img.shields.io/badge/C%2B%2B20-跨平台%20SIMD%20(3.5ms)-F97316?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++20 SIMD" />
  <img src="https://img.shields.io/badge/Multi--Physics-热·电磁·压降·SPICE-8B5CF6?style=for-the-badge" alt="Multi-Physics" />
  <img src="https://img.shields.io/badge/Tests-45%2F45%20Passing-22C55E?style=for-the-badge" alt="45/45 Passing" />
  <img src="https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge" alt="MIT License" />
</p>

> **🌐 免安装 3 秒在线体验（纯浏览器本地运行 · 0 后端 · 0 上传 · 支持直接拖入你的 `.epcb2` / `.epro2`）：**
>
> **[🚀 五合一驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** &nbsp;｜&nbsp; **[🔬 2D 透视台 (`#golden`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#golden)** &nbsp;｜&nbsp; **[🚨 0-DRC 故障拦截 (`#faulty`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#faulty)** &nbsp;｜&nbsp; **[🧊 3D 电流动画 (`#3d`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#3d)** &nbsp;｜&nbsp; **[📊 10关看板 (`#report`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#report)** &nbsp;｜&nbsp; **[🌡️ 多物理场实算 (`#sim`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#sim)**

<br/>

<img src="./docs/assets/hero_xray_chain_highlight.png" alt="JLC EDA X-Ray Guard — 6层255器件实板透视、同类链路4通道高亮与故障红框精确拦截" width="100%" />

<table>
  <tr>
    <td align="center" width="25%"><h3>⚡ 0.3s / 3.5ms</h3><sub>纯 Python 离线 10 关审计<br/>可选 C++20 连续间距核</sub></td>
    <td align="center" width="25%"><h3>🌡️ 4 大物理场实算</h3><sub>2.5D 热 · FDTD 电磁 · Laplace 压降<br/>本机 LTspice · 零外链实验室</sub></td>
    <td align="center" width="25%"><h3>🧩 严格解耦 · 18 命令</h3><sub>核心 0 强制依赖 · 按需装拔<br/>查料 / 写图防幻觉 / 出生产包</sub></td>
    <td align="center" width="25%"><h3>🤖 全模型 · 跨平台</h3><sub>Windows / Linux / macOS<br/>内置 AGENTS.md · 0 插件直跑</sub></td>
  </tr>
</table>

</div>

> [!IMPORTANT]
> **一句大白话：它补上了传统 EDA 原生 DRC 的 4 大盲区**
> 传统 DRC 只查「两根线碰没碰到、有没有飞线」；但它 **① 查不出多相电源/BMS/驱控板里单路错连 GND**，**② 查不出原理图改引脚后漏同步 PCB**，**③ 算不了铜皮热温升/细铜颈/地平面跨分割 EMI**，**④ 没法在 50 毫秒内给 AI 返回精确避让坐标**。
>
> `jlc-eda-xray-guard`（实测适配嘉立创 EDA 专业版 `v4.1.70+` / `v4.1.128`）直读 `.eprj3` / `.epcb2` / `.esch2` / `.epro2` 底层真几何，并隔离桥接官方 `lceda-pro` CLI，打通 **原理图 → 电气分级与分区四步审稿 → 布局 → 布线 → 铺铜与仿真 → 生产出包** 完整闭环（**严禁传统自动布局布线与一切形式的“一键端到端黑盒生成”**）。参赛话题：`#嘉立创EDA AI生态热身赛`

---

## 一、不管你画什么板子，都能直接用（5 大硬件领域对号入座）

底层解析、几何门禁、多通道同构、布局黄框校验与多物理场求解 **100% 行业无关**，自动适配 1–8 层+ 任意尺寸板卡（C++20 铺铜审计自动识别 `GND/PGND/AGND` 与 `+3V3/+5V/VIN/VOUT/VBAT` 等任意电源面）：

| 你的硬件项目 | 传统 DRC 最易漏掉的坑 | 一键直接抓什么 |
| :--- | :--- | :--- |
| **⚡ 高端电源 / 多相 VRM / Buck-Boost / GaN** | 多相单路接错网；大电流铜皮细铜颈；无热/EMI 预演 | `iso` 抓多相不一致 + `sim` 实算温升/压降/EMI/SPICE + `native-audit` 查铜颈 + 虚拟万用表 |
| **🧠 单片机 / STM32 / ESP32 / FPGA 核心板** | 百脚改图漏同步；晶振/USB 悬空死端；QFN 盘中孔吸锡 | `schdiff` 0.45s 逐脚对账 + `audit` 10 关拦截 + `layout-check` 防黄框互咬 + `view3d` 炸开看换层 |
| **🔋 锂电 BMS 保护板（6S–24S）** | 十几串均衡采样高度重复，单串错阻/漏线但 0-DRC | `iso` 6-Hop 秒查全部电芯串 + `2×2` 锁视角逐串找茬 |
| **🏭 工业 PLC / 多路 ADC / 隔离接口 / 功放** | 4/8/16 路光耦/TVS/运放前端漏一颗上拉或极性画反 | `iso` 跨无源件穿透定位 + 2D X-Ray 同类链路同亮 + 逐脚打卡 |
| **⚙️ 电机驱控 / 伺服 / 混合信号功率板** | 同时叠满大电流平面 + 高频开关 + 多路 MCU + 模拟采样 | 仓库内置 **DC-DC 电源模块** + **6 层 255 件高密功率板** 双实测基准，轻松覆盖常规板卡 |

---

## 二、大白话看懂：从原理图 → 布局 → 布线 → 铺铜出包，每一步解决什么？

```mermaid
flowchart LR
    S1["① 原理图 & 查料<br/>schdiff · lcsc"] --> S2["② 正向布局<br/>layout-check · 2×2找茬"]
    S2 --> S3["③ 布线硬门禁<br/>audit 10关 · 6-Hop同构"]
    S3 --> S4["④ 铺铜 · 多物理场 · 出包<br/>sim · view3d · pack · drc"]
```

| 硬件研发阶段 | 以前最头疼的痛点（大白话） | 本工具怎么解决（对应命令） | 真实板卡实测效果 |
| :--- | :--- | :--- | :--- |
| **1️⃣ 原理图 & 查料** | 百脚芯片改完原理图漏同步 PCB；AI 写脚本常瞎编不存在的封装或 `eda.*` API。 | • **`schdiff`**：不开 EDA，直读全部 `.esch2` 页面逐脚比对 PCB 网表。<br/>• **`lcsc` / `lint`**：在线查立创真引脚封装；跑脚本前 5 ms 静态验 API 防幻觉。 | **0.45 秒**对完 5 页原理图 **841 脚**，错网直接报 PCB 毫米坐标；5 ms 拦下瞎编 API。 |
| **2️⃣ 正向布局** | 密板摆件黄框互咬、塑封体碰撞、焊盘压入异件本体，或者多通道摆歪/反极性。 | • **`layout-check`**：50 ms 离线查 L1 塑封体 + L2 纯黄框净距（`≥ 0.10 mm`），直接输出**正交推开向量 `push`**。<br/>• **2×2 找茬 & C++20 布局核**：四路锁视角对比 + 功率障壁冲突加速。 | 50 ms 给精确毫米避让方向；C++20 冲突扫描 **6,850 万次/秒**；极性错位 1 秒定位。 |
| **3️⃣ 布线硬门禁** | 原生 DRC=0 但单路错连上电炸芯片；90° 死拐角、酸蚀锐角、窄线、悬空天线、细脚盘中孔。 | • **`audit`（10 关）+ `iso`（6-Hop）**：一口气拦 10 类几何/DFM/多路同构缺陷，7 项板厂阈值命令行可调。<br/>• **`native-audit`**：可选跨平台 C++20 连续双精度间距审计。 | 6 层 255 件（2,348 线 / 1,026 孔）纯 Python **`~0.3 秒`**，C++20 全板间距 **`3.5 ms`**。 |
| **4️⃣ 铺铜 · 仿真 · 出包** | 内层铜皮被过孔割成细铜颈/孤岛；官方 CLI 不支持热/电磁/SPICE 仿真；发厂前没法测板。 | • **`sim`**：4 求解器实算 2.5D 红外热成像（网页可点击钻热过孔）+ 2D FDTD 电磁波 + 2D Laplace 压降 + LTspice。<br/>• **`view3d` / `bundle` / `pack` / `drc`**：3D 炸开、冷态虚拟万用表、隔离原生 DRC 与 SHA-256 生产出包。 | 电源板热仿真能量守恒误差 **`0.0%`**（加 18 热孔结温 `162.4°C → 98.3°C`）；跨分割 EMI 量化恶化 **`+14.2 dB`**。 |

---

## 三、傻瓜式 3 步上手（小白 / 工程师 / 任意 AI 都能 1 分钟跑通）

> [!TIP]
> **第 0 招（什么都不装，3 秒就能试）：**
> 打开 **[五合一在线驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** → 既可以直接体验 2D 透视 / 故障拦截 / 3D 电流动画 / 10 关滑块 / 多物理场仿真实验室，也可以把你自己的 **`.epcb2` 或 `.epro2` 直接拖进浏览器**，纯本地零上传免费体检！

### ✅ 第 1 步：安装（仅需 Python 3.10+，核心 0 第三方依赖）

```bash
git clone https://github.com/arvinssss/jlc-eda-xray-guard-.git
cd jlc-eda-xray-guard-
pip install -e .
```

<details>
<summary>💡 <b>可选扩展：免安装直跑 / 开启多物理场仿真 / 编译跨平台 C++20 极速核</b></summary>

- **免安装直接运行**：
  - Windows PowerShell：`$env:PYTHONPATH = "$PWD\src"; py -X utf8 -m jlc_xray_guard --help`
  - Linux / macOS：`PYTHONPATH=src python3 -m jlc_xray_guard --help`
- **开启多物理场 PDE 仿真（`sim`）**：
  ```bash
  pip install -e ".[physics]"   # 仅安装 numpy + scipy；若本机装有 LTspice 会自动接入瞬态波形
  ```
- **开启跨平台 C++20 极速核（`native-audit`，不编时纯 Python 全功能独立运行）**：
  ```bash
  python3 native/build.py        # Linux (.so) / macOS (.dylib)
  py -X utf8 native/build.py     # Windows (.dll)
  ```
</details>

---

### ✅ 第 2 步：6 句「傻瓜命令」照抄就能给任意板子做全套体检

把 `<你的工程路径>` 换成你的 `.eprj3` 文件夹、`.epcb2` 或 `.epro2` 文件即可：

```bash
# ① 10 关离线硬门禁体检（90°拐角 / 窄线 / 悬空 / 环宽 / 边距 / 盘中孔 / 6-Hop 多路错连）
jlc-xray-guard audit <你的工程路径>

# ② 离线原理图 ↔ PCB 逐脚网表对账（不开 EDA，抓漏同步和接错网）
jlc-xray-guard schdiff <你的工程路径>

# ③ 50 ms 正向布局纯黄框门禁（查撞件并给出正交 push 避让向量）
jlc-xray-guard layout-check <你的工程路径>

# ④ 多物理场实算实验室（热成像可点钻过孔 + FDTD 电磁波 + 铜皮压降 + LTspice）
jlc-xray-guard sim <你的工程路径> -o out/sim_lab.html

# ⑤ 一键出交互报告 & 3D 悬空栈层炸开 & 2D X-Ray 审板台（均零外链，双击打开）
jlc-xray-guard report <你的工程路径> -o out/report.html
jlc-xray-guard view3d <你的工程路径> -o out/board3d.html
jlc-xray-guard bundle <你的工程路径> -o out/studio.html
```

#### 🚦 看懂结果只需看 3 个红绿灯（统一退出码契约）

| 退出码 | 含义 | 下一步动作 |
| :---: | :--- | :--- |
| 🟢 **`0`** | **全绿过关（`PASS`）** | 无 ERROR 级硬伤，放心进入下一步或发厂。 |
| 🔴 **`2`** | **抓到真缺陷（`FAIL`）** | 按输出的 `rule_id` + 毫米坐标 `[x, y]` / `push` 向量定点修复。 |
| 🟡 **`4`** | **可选组件未装（`UNKNOWN / NOT_BUILT`）** | 本机缺 `lceda-pro` / C++20 / `numpy`，**绝不假装通过**，如实提示。 |

---

### ✅ 第 3 步：懒得敲命令？复制下面这段话直接发给「任意 AI 工具」

仓库根目录已内置跨模型标准 **[AGENTS.md](./AGENTS.md)** 与 **[skill/SKILL.md](./skill/SKILL.md)**。**Claude Code / Cursor / Codex / DeepSeek / Qwen / Trae / OpenCode / Antigravity** 均可零插件、零 MCP 直接开跑：

```text
请先读仓库根目录的 AGENTS.md，然后对我的嘉立创工程 <你的工程路径> 做一次打板前只读全面体检：
1. 跑 `jlc-xray-guard audit <路径> --json`（10 关门禁，不要擅自加 --allow-diff）与 `layout-check <路径> --json`；
2. 若有原理图，跑 `jlc-xray-guard schdiff <路径> --json` 逐脚对账；
3. 导出 `out/report.html`、`out/board3d.html`、`out/studio.html`（若已装 physics 顺带跑 `sim` 导出 `out/sim_lab.html`）；
4. 按「致命 ERROR（附毫米坐标与改法）→ WARN 警告 → 过关总结 → 报告路径」清晰汇报。
```

> 更多场景提示词模板见 [docs/PROMPTS.md](./docs/PROMPTS.md)。

---

## 四、核心能力对比与实景展示

<p align="center">
  <img src="./docs/assets/chain_isomorphism_flow.png" alt="6-Hop 同类链路穿透比对与交互式 X-Ray 审板台五大核心能力" width="100%" />
</p>

<p align="center">
  <img src="./docs/assets/audit_gate_dashboard.png" alt="10 关离线硬门禁过关全景矩阵与单核纯 Python 毫秒级耗时拆解" width="100%" />
</p>

| 能力维度 | 传统 EDA 原生 DRC | 人工逐层核查 | **JLC EDA X-Ray Guard v0.3** |
| :--- | :---: | :---: | :--- |
| **多通道 6-Hop 同构（抓 0-DRC 错连）** | ❌ 查不出 | ⚠️ 极易漏看 | ✅ **16 ms 穿透 6 跳无源件，毫秒锁死错连坐标** |
| **原理图 ↔ PCB 逐脚对账 (`schdiff`)** | ❌ 漏同步难察觉 | ⚠️ 百脚不可行 | ✅ **直读 `.esch2`，841 脚 0 误报，约 `0.45 s`** |
| **正向布局纯黄框门禁 (`layout-check`)** | ⚠️ 仅基础碰撞 | ❌ 靠眼估距 | ✅ **50 ms 离线查 `layer48`+`layer3` 并吐出 `push` 向量** |
| **多物理场数值仿真 (`sim`)** | ❌ CLI 不支持 | ❌ 需昂贵商业软件 | ✅ **2.5D 热 + FDTD 电磁 + Laplace 压降 + LTspice 零外链网页** |
| **10 道离线 DFM 门禁 + 板厂阈值覆盖** | ⚠️ 缺 R1/G43 | ❌ 难量化 | ✅ **10 关硬规则 + 7 个 CLI 覆盖参数 + 交互滑块** |
| **防幻觉 API 静态校验 & 隔离出包 (`eda_exec`)** | ❌ 运行超时才报错 | ❌ 手动点导出 | ✅ **5 ms 静态验 `eda.*` 方法名 + 隔离出 Gerber/BOM/CPL 验哈希** |
| **2D X-Ray / 3D 炸开 / 虚拟万用表** | ⚠️ 仅静态外观 | ❌ 无冷态求解 | ✅ **同亮 4 路 + 2×2 找茬 + 3D Z 轴炸开脉冲 + 节点矩阵万用表** |
| **执行速度与 AI 闭环成本** | 🐢 `3–10 s` | 🐢 小时级 | ⚡ **Python `13–315 ms` / C++20 `3.5 ms`，0 插件开销** |

---

## 五、高内聚低耦合架构 & 18 条完整命令

所有模块按**严格解耦独立子包**设计（并由 `test_module_decoupling_boundaries` 单元测试自动守护，互不循环依赖、可单独复用或按需裁剪）：

```mermaid
flowchart TB
    IN["任意 EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .esch2 / .epro2"]

    subgraph CORE["① 核心离线解析与审计层（纯 Python 标准库 · 0 依赖）"]
      P1["epcb_parser / esch_parser<br/>V3日志重放 · 底层镜像校准 · DSU网表"]
      R1["rules_gate + isomorphism<br/>10道离线DFM门禁 · G45 6-Hop同构"]
      SD["sch_diff<br/>SCH ↔ PCB 逐脚双向对账"]
    end

    subgraph DECOUPLED["② 四大独立解耦专业引擎（互不耦合 · 按需启用）"]
      CY["courtyard.py<br/>50ms L1/L2 纯黄框门禁 + push向量"]
      PH["physics/ (可选 numpy/scipy)<br/>Laplace压降 · 2.5D热 · FDTD电磁 · LTspice"]
      NT["native/ (可选跨平台 C++20)<br/>3.5ms连续间距 · 8.7ms铜颈 · 68.5M/s布局"]
      EX["eda_exec/ + lceda_bridge<br/>5ms API防幻觉lint · invoke · lcsc · pack · drc"]
    end

    subgraph OUT["③ 零外链交互可视化 & 全模型统一出口"]
      VIS["report / view3d / bundle / studio / sim_lab<br/>单文件离线 HTML · GitHub Pages 五合一驾驶舱"]
      CLI["Unified CLI (18 命令) & Python SDK<br/>AGENTS.md · 任意 AI Agent / CI 零配置调用"]
    end

    IN --> P1
    IN --> CY
    IN --> PH
    IN --> EX
    P1 --> R1 & SD & NT & VIS
    R1 & SD & CY & PH & NT & EX --> CLI
    PH --> VIS
```

<details>
<summary>📋 <b>点此展开：全部 18 条 CLI 命令速查表</b></summary>

| 命令 | 所属解耦模块 | 一句话用途 |
| :--- | :---: | :--- |
| `audit <path>` | `rules_gate` | 10 关离线几何 + DFM + 6-Hop 同构审计（支持 7 项板厂阈值覆盖） |
| `schdiff <eprj3>` | `sch_diff` | 离线原理图 `.esch2` ↔ PCB 逐脚网表双向对账 |
| `iso <path>` | `isomorphism` | 单独运行 G45 6-Hop 多通道重复电路同构证明 |
| `layout-check <path>` | `courtyard` | 50 ms 离线 L1 塑封体 + L2 纯黄框正向布局门禁，输出正交 `push` 向量 |
| `sim <path> -o lab.html` | `physics` *(可选)* | 4 求解器多物理场实算（Laplace / 2.5D 热 / FDTD 电磁 / LTspice） |
| `report <path> -o <html>` | `report_builder` | 任意板卡生成零外链 10 关 + 板厂阈值滑块交互体检网页 |
| `view3d <path> -o <html>` | `view3d_builder` | 任意板卡生成零外链 3D 悬空栈层炸开 + 网络脉冲高亮网页 |
| `bundle <path> -o <html>` | `bundler` | 导出零依赖 2D X-Ray 审板台（`--blank` 导出通用空白拖放版） |
| `native-audit <path>` | `native/` *(可选)* | 3.5 ms 跨平台 C++20 连续间距 + 铜颈审计（支持 `--gnd-net`/`--pwr-net`） |
| `lint <js_path>` | `eda_exec` | 5 ms 离线静态校验 JS 的 `eda.*` API 方法名（防 AI 幻觉） |
| `invoke <script.js>` | `eda_exec` | 先自动 `lint`，再通过官方 `lceda-pro` 隔离执行脚本（默认只读副本） |
| `lcsc <query>` | `eda_exec` | 在线查询立创商城 C 编号/关键字的真符号、封装、引脚与 3D 模型 |
| `pack <eprj3> -o <dir>` | `eda_exec` | 从隔离副本导出 Gerber / BOM / CPL 生产包并核验魔数与 SHA-256 |
| `drc <eprj3>` | `lceda_bridge` | 在临时隔离副本上调用官方 `lceda-pro --headless` 原生 DRC |
| `studio` | `studio_server` | 启动本地交互式 2D X-Ray 审板 HTTP 服务（支持局域网平板） |
| `extract <path>` | `epcb_parser` | 导出底层精确解析几何、底层镜像校准焊盘与网表 JSON |
| `doctor` | `lceda_bridge` + `native` | 一次性检查官方 `lceda-pro` CLI 与 C++20 原生内核就绪状态 |
| `plan` *(垂直插件示例)* | `fc_planner` | 可扩展红黑榜选料顾问 + MCU 零冲突引脚规划示例（可按需换料表） |
</details>

<details>
<summary>🛡️ <b>点此展开：10 道离线硬门禁明细 & 跨平台 C++20 加速核（7,207 行）</b></summary>

| # | 规则 ID | 分类 | 级别 | 判据与默认门槛（JLC 6L 1oz） | CLI 覆盖参数 |
| :-: | :--- | :---: | :---: | :--- | :--- |
| 1 | `GEOM-ORTHO-90` | 几何 | `ERROR` | 游离 90° 死拐角（自动豁免焊盘/过孔/铜条及合法八方向 Y/T 分叉） | — |
| 2 | `GEOM-ACUTE-TRAP` | 几何 | `WARN` | `< 78°` 锐角交汇（酸蚀陷阱风险） | — |
| 3 | `GEOM-NON-OCTILINEAR` | 几何 | `ERROR` | 非 `0° / 45° / 90°` 歪斜走线（内置 `5 µm` 吸附） | `--snap-eps` |
| 4 | `GEOM-NARROW-TRACE` | DFM | `W / E` | 线宽 `< 0.127 mm` 告警 / `< 0.090 mm` 阻断 | `--min-trace-warn` / `--min-trace-error` |
| 5 | `TOPO-SAME-NET-OVERLAP` | 拓扑 | `WARN` | 同层同网重复叠线 `> 0.020 mm` | `--same-net-overlap` |
| 6 | `TOPO-DANGLING-STUB` | 拓扑 | `WARN` | G43 悬空死端线头（严格校验同网锚点与线段 T 接） | — |
| 7 | `GEOM-VIA-ANNULAR-WALL` | DFM | `ERROR` | 过孔铜环 `< 0.075 mm` 或邻孔钻孔壁距 `< 0.300 mm` | `--via-annular` / `--via-wall` |
| 8 | `GEOM-EDGE-CLEARANCE` | DFM | `ERROR` | 铜皮/过孔/旋转焊盘距板框 `< 0.300 mm` | `--edge-clearance` |
| 9 | `GEOM-VIA-IN-PAD` | DFM | `ERROR` | R1 盘中孔禁令：细间距小焊盘禁打裸过孔 | — |
| 10 | `ISO-6HOP` | 拓扑 | `ERROR` | G45 6-Hop 多通道重复电路同构证明（`FATAL GED > 0` 阻断） | `--allow-diff` / `--depth` |

**可选跨平台 C++20 加速核（标准 `std::thread`，Windows `.dll` / Linux `.so` / macOS `.dylib`，非 AVX-512 自动标量回退）**：
- **[`native/pcb_turbo.cpp`](./native/pcb_turbo.cpp)**（5,040 行）：6 层 255 件全板连续间距审计 **`3.5 ms`** + 4 平面 `0.10 mm` 形态学铜颈预审 **`8.7 ms`** + 八方向连续推挤松弛。
- **[`native/pcb_placer_turbo.cpp`](./native/pcb_placer_turbo.cpp)**（2,167 行）：16 路 AVX-512 功率障壁向量化，50,000 次冲突扫描 **`0.73 ms`（6,850 万次/秒）**。详见 [native/README.md](./native/README.md)。
</details>

<details>
<summary>🧪 <b>点此展开：仓库内置 4 套公开脱敏实板复现命令 & Python SDK 示例</b></summary>

1. **电源模块正例**：`jlc-xray-guard audit examples/buck_40v3a_module` + `schdiff` + `layout-check` + `sim -o out/sim.html` → 全部 `PASS`（exit `0`），`audit ~14 ms`，40/40 脚对齐，热/电磁/压降/LTspice 四求解器实测通过。
2. **6 层 255 件高密板正例**：`jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9` + `schdiff` + `native-audit` → 10 关全绿、`411/412` 严格同构、841 脚 0 差异、C++20 连续间距 `0` 违例（`3.5 ms`）。
3. **0-DRC 故障实战负例**：`jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` + `schdiff` → 精准抓出 `GEOM-ORTHO-90 @ [25.4, 63.5]`、`ISO-6HOP @ [62.94, 72.82]` 与 `SCH-PIN-NET-MISMATCH R_GH2U.2`（exit `2`）。
4. **旧工艺召回负例**：`jlc-xray-guard audit examples/esc_single_40x40` → 稳定召回 83 窄线 / 135 非八方向 / 18 盘中孔 / 4 悬空 / 2 直角 / 6 锐角（exit `2`）。

```python
from jlc_xray_guard import build_audit_report_html, build_view3d_html, run_board_audit
from jlc_xray_guard.courtyard import run_layout_check
from jlc_xray_guard.physics import run_multiphysics_sim

audit = run_board_audit("examples/buck_40v3a_module")
layout = run_layout_check("examples/buck_40v3a_module")
sim = run_multiphysics_sim("examples/buck_40v3a_module", output_html="out/sim_lab.html")
```

更多深度文档：[AGENTS.md](./AGENTS.md) ｜ [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) ｜ [docs/USAGE.md](./docs/USAGE.md) ｜ [docs/PROMPTS.md](./docs/PROMPTS.md) ｜ [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md) ｜ [native/README.md](./native/README.md)
</details>

---

## 六、验收对照表 & 开源协议

| 编号 | 核心验收项 | 一键验证命令 | 实测结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 无损解析 `.eprj3`/`.epcb2` 与底层全角 MirrorY + 槽孔提取 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 255 件 / 860 焊盘 / 6 层，底层 `0°/90°/180°/270°` 与 `slots` 精确对齐 | ✅ |
| T2 | 10 关离线硬门禁 + 6-Hop 多通道同构（正/负例） | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 黄金板 `0E/0W` (`411/412`)；故障板拦截直角 + 6-Hop（exit `2`） | ✅ |
| T3 | 原理图 `.esch2` 只读解析 + SCH↔PCB 逐脚对账 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` | 黄金板 841 脚 0 误报；故障板命中 `R_GH2U.2`，`< 800 ms` | ✅ |
| T4 | 50 ms 正向布局纯黄框门禁 + 正交 `push` 向量 | `jlc-xray-guard layout-check examples/buck_40v3a_module --json` | `buck` 16 件 `PASS`；重叠样板精准输出 `push` 毫米向量 | ✅ |
| T5 | 4 求解器多物理场仿真 + 零外链网页实验室 | `jlc-xray-guard sim examples/buck_40v3a_module -o out/sim.html` | 热/电磁/压降/LTspice 全通，能量误差 `0.0%`，外部 CDN 为 `0` | ✅ |
| T6 | 5 ms JS API 防幻觉静态 `lint` + 受控 `invoke` 门禁 | `jlc-xray-guard lint src/jlc_xray_guard/eda_exec/scripts --json` | 内置脚本全绿；伪造 API 5 ms 阻断（exit `2`）；缺客户端返回 `4` | ✅ |
| T7 | 零外链 2D/3D/看板导出 + C++20 核 + 45 项单测 | `python -m unittest discover -s tests -v` | **45/45 全绿**（含模块解耦边界守护、底层 MirrorY 与跨平台 C++20 实测） | ✅ |

- **开源协议**：[MIT License](./LICENSE)
- **工程免责声明**：本工具提供的离线门禁、同构证明、布局校验、多物理场数值仿真与虚拟万用表均为辅助工程审计手段；**生产发厂前仍须以嘉立创 EDA 原生 DRC 与打样实测结果为准**。
