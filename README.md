<div align="center">

# 🔬 JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

### **面向全行业嘉立创 EDA 专业版 PCB 的毫秒级「X 光透视」与发厂前硬门禁**
**不管是高端电源、单片机/FPGA 核心板、多串 BMS、工业采集板还是功率驱控——把「0-DRC 却上电翻车」扼杀在打板之前。**

<p>
  <a href="https://arvinssss.github.io/jlc-eda-xray-guard-/"><img src="https://img.shields.io/badge/Live%20Demo-五合一在线审板与仿真台-EC4899?style=for-the-badge" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20零第三方依赖-38BDF8?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ Zero Deps" />
  <img src="https://img.shields.io/badge/C%2B%2B20-跨平台%20SIMD%20(3.5ms)-F97316?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++20 SIMD" />
  <img src="https://img.shields.io/badge/EasyEDA%20Pro-v4.1.70%2B%20实测%20v4.1.128-10B981?style=for-the-badge" alt="EasyEDA Pro v4.1.128" />
  <img src="https://img.shields.io/badge/Tests-44%2F44%20Passing-22C55E?style=for-the-badge" alt="44/44 Passing" />
  <img src="https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge" alt="MIT License" />
</p>

> **🌐 免安装直接体验（纯浏览器本地运行 · 0 后端 · 0 上传 · 支持直接拖入你自己的 `.epcb2` / `.epro2`）：**
>
> **[🚀 打开五合一审板与仿真驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** &nbsp;｜&nbsp; **[🔬 2D 透视台 (`#golden`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#golden)** &nbsp;｜&nbsp; **[🚨 0-DRC 故障拦截 (`#faulty`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#faulty)** &nbsp;｜&nbsp; **[🧊 3D 电流动画 (`#3d`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#3d)** &nbsp;｜&nbsp; **[📊 10关看板 (`#report`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#report)** &nbsp;｜&nbsp; **[🌡️ 多物理场实算实验室 (`#sim`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#sim)**

<br/>

<img src="./docs/assets/hero_xray_chain_highlight.png" alt="JLC EDA X-Ray Guard — 6层255器件实板透视、同类链路4通道高亮与故障红框精确拦截" width="100%" />

</div>

> [!IMPORTANT]
> **一句大白话讲清为什么需要它：**
> 传统 EDA 自带的 DRC 只查「两根线碰没碰到、有没有飞线」；但它**查不出你在多相电源或 BMS 里把其中一路的电阻错连到了 GND**，查不出**改完单片机原理图引脚却忘了同步到 PCB**，也查不出**大电流铜皮被过孔割成了一丝快烧断的细铜颈**。
>
> `jlc-eda-xray-guard` 直接绕过沉重的 GUI，**0.01–0.3 秒（纯 Python）或 3.5 毫秒（可选跨平台 C++20）**直读嘉立创专业版 `.eprj3` / `.epcb2` / `.esch2` / `.epro2` 底层真几何，覆盖 **原理图 → 布局 → 布线 → 铺铜** 全链路体检。
>
> **全行业通用 · 全模型通用**：不绑定任何电路品类，不绑定特定 IDE/模型/MCP 插件，任何工程师或 AI Agent 克隆仓库即可直跑。参赛话题：`#嘉立创EDA AI生态热身赛`

---

## 一、不管你画什么板子，都能直接用！（5 大硬件领域对号入座）

本引擎底层**100% 行业无关**——只认标准 PCB 几何、铜皮叠层、网表与重复通道拓扑，自动适配 1 层到 8 层+ 任意尺寸板卡（C++20 铺铜审计自动识别 `GND / PGND / AGND` 与 `+3V3 / +5V / VIN / VOUT / VBAT` 等任意电源面）：

| 你的硬件项目 | 传统 DRC 最常漏掉的翻车坑 | 本工具一键帮你抓什么 |
| :--- | :--- | :--- |
| **⚡ 高端电源 / 多相 VRM / 大电流 Buck-Boost / GaN 电源** | 多相并联有一相自举/采样电阻接错网；大电流内层铜皮被过孔切出脆弱细铜颈；改了反馈分压原理图忘了同步 PCB | `iso` 秒抓多相不一致 + `schdiff` 逐脚核对反馈/使能网 + `native-audit` 查铜颈与连续间距 + 虚拟万用表冷态测输出对地短路与分压阻值 |
| **🧠 单片机 / STM32 / ESP32 / FPGA / Linux 核心板** | 百脚芯片改完原理图漏同步 PCB；晶振/USB/SWD 留悬空天线死端；密脚 QFN/BGA 细焊盘误打裸过孔吸锡虚焊；铜皮太靠板边被 V-cut 切伤 | `schdiff` 0.5 秒逐脚核对全部网表 + `audit` 10 关拦截盘中孔/悬空/窄线/板边距 + `view3d` 炸开看高速线换层与参考地平面 |
| **🔋 锂电 BMS 保护板（6S–24S）** | 十几串电芯均衡与采样电路高度重复，第 9 串阻容错值或漏线，原生 DRC=0 但上电直接烧均衡芯片 | `iso` 6-Hop 自动聚类全部电芯串、秒抓单串错连 + `2×2` 锁视角逐串对比 |
| **🏭 工业 PLC / 多路 ADC / RS485·CAN 隔离 / 多声道功放** | 4/8/16 路光耦、TVS、共模电感、运放前端有一路少一颗上拉或极性画反，肉眼逐层翻看极易看花眼 | `iso` 穿透 6 跳无源件定位差异 + 2D X-Ray 同类链路一键同亮 + 逐脚过关打卡 |
| **⚙️ 电机驱控 / 伺服 / 功率板（高密压力测试样板）** | 同时叠满大电流功率平面 + 高频开关 + 多路高速 MCU + 模拟采样，属于最复杂的混合信号板 | 仓库内置 **DC-DC 降压电源模块** 与 **6 层 255 件高密功率板** 双重实测基准——连最复杂的混合信号 6 层板都能毫秒过关，常规板卡轻松覆盖 |

---

## 二、大白话看懂：从原理图 → 布局 → 布线 → 铺铜，每一步解决了什么？

```mermaid
flowchart LR
    S1["① 原理图 & 选料<br/>不错网 · 不漏同步"] --> S2["② PCB 布局<br/>摆得齐 · 不挡道"]
    S2 --> S3["③ PCB 布线<br/>抓 0-DRC 错连 · 灭硬伤"]
    S3 --> S4["④ 铺铜 & 发厂终审<br/>防铜颈孤岛 · 3D/万用表预演"]
```

### 1️⃣ 原理图阶段 —— 「百脚芯片改完图，别再漏同步到 PCB」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 单片机/FPGA/电源板动辄几百个引脚，后期改了一根使能脚或分压电阻，忘了更新 PCB 或多改错一个网络名——**打板回来焊好才发现接错脚，整批报废**。 | • **离线原理图 ↔ PCB 逐脚对账（`schdiff`）**：不用开 EDA，直读全部 `.esch2` 页面并跑并查集网络传播，把原理图每只脚跟 PCB 焊盘逐一核对。<br/>• **可扩展选料规则插件（`plan`）**：内置红黑榜选料与引脚防冲突示例（自带飞控模板，可按需替换成自己的电源/MCU 料表）。 | **0.45 秒**核完 5 页原理图 + **841 个引脚**，多件、少件、漏脚、错网直接报出 PCB 毫米坐标。 |

---

### 2️⃣ PCB 布局阶段 —— 「器件别摆死、功率热墙别挡住信号路」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 密板子放满 200+ 颗器件，摆完才发现大功率器件挡死了控制/采样走线、黄框互咬、QFN 旁边扇不出过孔，或者多相电源/多路功放有一路摆歪、极性摆反。 | • **离线 L1/L2 正向布局纯黄框门禁（`layout-check`）**：50 ms 离线查塑封体碰撞 + Layer 3 纯黄框净距（`≥ 0.10 mm`）+ 不压焊盘，撞件直接输出**单轴正交推开向量 `push`**。<br/>• **C++20 布局冲突加速核（`pcb_placer_turbo`）** + **2×2 同步锁视角找茬（`studio` / `bundle`）**。 | 50 ms 给出精确 `push` 避让毫米向量；C++20 冲突扫描 **6,850 万次/秒**；四路极性/丝印错位肉眼 **1 秒定位**。 |

---

### 3️⃣ PCB 布线阶段 —— 「专治『0-DRC 却上电翻车』和各类走线硬伤」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| **最坑的盲区**：多相电源、BMS 或驱动板跑原生 DRC 显示 **0 错误**，通电瞬间烧芯片——只因其中一路一颗采样/栅极电阻错连了 GND。此外还有游离 90° 拐角、锐角酸蚀陷阱、窄线、悬空天线死端、密脚盘中孔吸锡虚焊。 | • **10 道离线硬门禁（`audit`）**：一口气拦住 90° 拐角、锐角、非八方向、窄线、同网叠线、悬空死端、过孔环宽/孔壁距、板边净距、盘中孔，并支持命令行按任意板厂工艺改门槛。<br/>• **G45 6-Hop 同类链路同构（`iso`）**：自动穿透 6 级阻容/二极管/MOS 比对任意重复通道，秒杀 0-DRC 隐藏错连。<br/>• **C++20 连续间距审计 & 八方向推挤（`native-audit` / `pcb_turbo`）**：纯自研确定性几何求解。 | 6 层 255 件（2,348 线 + 1,026 孔）纯 Python 10 关仅 **`~0.3 秒`**，C++20 连续双精度全板间距审计仅 **`3.5 ms`**。 |

---

### 4️⃣ 铺铜 & 发厂终审阶段 —— 「铜皮别蚀成细颈孤岛，发厂前先在电脑里『通电测一遍』」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 电源/地平面被密密麻麻的过孔切成了「孤岛」或「一丝细铜颈」，大电流一过直接烧黑板子；官方 CLI 又不支持热/电磁/SPICE 仿真，发厂前两眼一抹黑。 | • **解耦多物理场数值仿真实验室（`sim`）**：补齐官方 CLI 空白——实算 2D Laplace 铜皮电流密度/压降、2.5D DELPHI 芯片结温热成像（网页支持直接点击钻热过孔）、3D PEEC + 2D FDTD 麦克斯韦电磁近场与本机 LTspice 瞬态示波器。<br/>• **C++20 4 线程 `0.10 mm` 形态学铜颈预审（`native-audit`）** + **3D 悬空 Z 轴炸开（`view3d`）** + **虚拟万用表 + 防幻觉脚本执行/出生产包（`lint` / `invoke` / `lcsc` / `pack` / `drc`）**。 | 电源板 2.5D 热仿真能量守恒误差 `0.0%`（加 18 热过孔结温 `162.4°C → 98.3°C`）；地平面跨分割 EMI 实测恶化 `+14.2 dB`；一键出 Gerber/BOM/CPL 并校验 SHA-256。 |

---

## 三、傻瓜式 3 步上手教程（小白 1 分钟学会）

> [!TIP]
> **第 0 招（什么都不装，3 秒就能试）：**
> 点开 **[在线四合一演示台](https://arvinssss.github.io/jlc-eda-xray-guard-/)** → 直接把你电脑里的 **`.epcb2` 或 `.epro2` 拖进页面**，纯本地浏览器解析、零上传，立刻看透视、亮链路、测虚拟万用表！

### ✅ 第 1 步：下载安装（只要 Python 3.10+，零第三方依赖包）

```bash
git clone https://github.com/arvinssss/jlc-eda-xray-guard-.git
cd jlc-eda-xray-guard-
pip install -e .
```

<details>
<summary>💡 <b>不想 pip install 或想开启 C++20 极速加速？点此展开（Windows / Mac / Linux）</b></summary>

- **免安装直跑（Windows PowerShell）**：
  ```powershell
  $env:PYTHONPATH = "$PWD\src"
  py -X utf8 -m jlc_xray_guard --help
  ```
- **免安装直跑（Linux / macOS）**：
  ```bash
  PYTHONPATH=src python3 -m jlc_xray_guard --help
  ```
- **可选：编译跨平台 C++20 极速核（不编时纯 Python 全功能 100% 独立运行）**：
  ```bash
  python3 native/build.py        # Linux (.so) / macOS (.dylib)
  py -X utf8 native/build.py     # Windows (.dll)
  ```
</details>

---

### ✅ 第 2 步：5 句「傻瓜命令」照抄就能给任意板子体检

把路径换成你自己的嘉立创工程目录（`.eprj3` 文件夹）、`.epcb2` 或 `.epro2` 即可：

```bash
# ① 一键 10 关硬门禁体检（查 90°拐角 / 窄线 / 悬空 / 环宽 / 板边距 / 盘中孔 / 多路错连）
jlc-xray-guard audit <你的工程路径>

# ② 离线核对「原理图 vs PCB」每一只脚有没有漏同步或接错网（不用开 EDA 软件）
jlc-xray-guard schdiff <你的工程路径>

# ③ 一键生成「交互式 10 关体检网页」（带板厂工艺阈值滑块，双击浏览器看）
jlc-xray-guard report <你的工程路径> -o out/report.html

# ④ 一键生成「任意板卡 3D 悬空栈层透视网页」（Z 轴炸开看穿层 + 点网络看脉冲流）
jlc-xray-guard view3d <你的工程路径> -o out/board3d.html

# ⑤ 一键生成「2D X-Ray 审板台网页」（同类链路高亮 + 逐脚打卡 + 2×2 找茬 + 虚拟万用表）
jlc-xray-guard bundle <你的工程路径> -o out/studio.html
```

#### 🚦 看懂结果只需看 3 个红绿灯（统一退出码）

| 退出码 | 含义（大白话） | 下一步干嘛 |
| :---: | :--- | :--- |
| 🟢 **`0`** | **全绿过关（PASS）** | 没有 ERROR 级硬伤，放心进入下一步 / 发厂。 |
| 🔴 **`2`** | **抓到真缺陷（FAIL）** | 照着输出的 **`rule_id` + 毫米坐标 `[x, y]` + 修复建议** 回 EDA 定点改。 |
| 🟡 **`4`** | **可选组件未装（UNKNOWN / NOT_BUILT）** | 本机未装 `lceda-pro` 或未编 C++20 核；工具**绝不假装通过**，如实提示。 |

---

### ✅ 第 3 步：懒得记命令？把下面这段话直接发给「任意 AI 工具」

仓库根目录已按跨模型标准内置 **[AGENTS.md](./AGENTS.md)** 与 **[skill/SKILL.md](./skill/SKILL.md)**。无论用 **Claude Code / Cursor / Codex / DeepSeek / Qwen / Trae / OpenCode / Antigravity**，零插件零配置，复制发送即可：

```text
请先读仓库根目录的 AGENTS.md，然后对我的嘉立创工程 <你的工程路径> 做一次打板前只读全面体检：
1. 跑 `jlc-xray-guard audit <路径> --json` 检查全部 10 道几何/DFM/6-Hop 门禁（不要擅自加 --allow-diff）；
2. 若有原理图，跑 `jlc-xray-guard schdiff <路径> --json` 核对每一只脚的网表；
3. 导出 `out/report.html`、`out/board3d.html` 和 `out/studio.html` 三份零外链离线报告；
4. 按「致命 ERROR（附毫米坐标和改法）→ WARN 警告 → 过关总结 → 报告路径」给我清楚汇报。
```

> 更多场景提示词（查多相电源/BMS 隐蔽错连、按严苛板厂改门槛、3 分钟现加一条自定义规则）见 [docs/PROMPTS.md](./docs/PROMPTS.md)。

---

## 四、直观看看：同类链路高亮 · 逐脚过关 · 10 关门禁实景

<p align="center">
  <img src="./docs/assets/chain_isomorphism_flow.png" alt="6-Hop 同类链路穿透比对与交互式 X-Ray 审板台五大核心能力" width="100%" />
</p>

<p align="center">
  <img src="./docs/assets/audit_gate_dashboard.png" alt="10 关离线硬门禁过关全景矩阵与单核纯 Python 毫秒级耗时拆解" width="100%" />
</p>

| 审查能力 | 传统 EDA 原生 DRC | 人工 2D 逐层核查 | **JLC EDA X-Ray Guard** |
| :--- | :---: | :---: | :--- |
| **多通道 6-Hop 同构（抓 0-DRC 单路错连）** | ❌ 查不出来 | ⚠️ 极易漏看阻容值/换层 | ✅ **16 ms 穿透 6 跳无源件，秒级锁死错连坐标** |
| **原理图 ↔ PCB 逐脚网表对账 (`schdiff`)** | ❌ 漏同步难察觉 | ⚠️ 百脚以上几乎不可行 | ✅ **直读 `.esch2`，841 脚 0 误报，约 `0.45 s`** |
| **10 道离线 DFM/几何硬门禁 + 阈值覆盖** | ⚠️ 缺 R1/G43/美学门禁 | ❌ 无法量化复现 | ✅ **10 条硬规则 + 7 个板厂阈值 CLI 覆盖** |
| **2×2 锁视角复用找茬 & 冷态虚拟万用表** | ❌ 无 | ❌ 来回拖拽易看花眼 | ✅ **多通道同步比对 + 发厂前冷态测阻值/压降** |
| **任意板卡 3D 悬空 Z 轴炸开 (`view3d`)** | ⚠️ 仅静态 3D 外观 | ❌ 看不见内层穿孔走向 | ✅ **1 秒生成 60 FPS 3D 炸开图 + 任意网络脉冲流** |
| **纯 Python / C++20 速度 & AI 闭环成本** | 🐢 启动重载 `3–10 s` | 🐢 小时级 | ⚡ **Python `13–315 ms` / C++20 `3.5 ms`，0 插件开销** |

---

## 五、10 道硬门禁清单 & 可选跨平台 C++20 加速核

<details open>
<summary><b>🛡️ 点此展开 / 折叠：10 道离线硬门禁清单（默认 JLC 6L 1oz 基线，CLI 可按任意板厂工艺覆盖）</b></summary>

| # | 规则 ID | 分类 | 级别 | 大白话判据与默认门槛 | CLI 覆盖参数 |
| :-: | :--- | :---: | :---: | :--- | :--- |
| 1 | `GEOM-ORTHO-90` | 几何 | `ERROR` | 游离 90° 死拐角（自动豁免焊盘/过孔/铜条锚点与合法八方向 Y/T 分叉） | — |
| 2 | `GEOM-ACUTE-TRAP` | 几何 | `WARN` | `< 78°` 锐角交汇（蚀刻药水滞留、酸蚀陷阱风险） | — |
| 3 | `GEOM-NON-OCTILINEAR` | 几何 | `ERROR` | 非 `0° / 45° / 90°` 歪斜走线（内置 `5 µm` 吸附防误报） | `--snap-eps` |
| 4 | `GEOM-NARROW-TRACE` | DFM | `W / E` | 走线过细：`< 0.127 mm` 告警 / `< 0.090 mm` 阻断 | `--min-trace-warn` / `--min-trace-error` |
| 5 | `TOPO-SAME-NET-OVERLAP` | 拓扑 | `WARN` | 同层同网重复叠线 `> 0.020 mm` | `--same-net-overlap` |
| 6 | `TOPO-DANGLING-STUB` | 拓扑 | `WARN` | G43 悬空死端线头（严格校验同网焊盘/过孔/铜皮/线段 T 接） | — |
| 7 | `GEOM-VIA-ANNULAR-WALL` | DFM | `ERROR` | 过孔铜环 `< 0.075 mm` 或邻孔钻孔壁距 `< 0.300 mm`（防破孔） | `--via-annular` / `--via-wall` |
| 8 | `GEOM-EDGE-CLEARANCE` | DFM | `ERROR` | 铜皮/过孔/旋转焊盘距板框 `< 0.300 mm`（防 V-cut 切伤漏铜） | `--edge-clearance` |
| 9 | `GEOM-VIA-IN-PAD` | DFM | `ERROR` | R1 盘中孔禁令：细间距小焊盘禁打裸过孔（防回流焊吸锡虚焊） | — |
| 10 | `ISO-6HOP` | 拓扑 | `ERROR` | G45 6-Hop 多通道重复电路同构证明（`FATAL GED > 0` 立即拦截） | `--allow-diff` / `--depth` |

</details>

### ⚡ 可选跨平台 C++20 加速内核（`native/` · 7,207 行手写 C++20 · Windows / Linux / macOS）

纯 Python 不编任何代码就能完整运行全部功能；编译可选 `native/` 后（标准 C++20 `std::thread`，自动生成 `.dll` / `.so` / `.dylib`，非 AVX-512 CPU 自动走标量回退），可自动识别任意板卡的地平面与主电源平面并解锁毫秒级物理计算：

| C++20 特化引擎 | 代码规模 | 核心物理计算能力 | 6 层 255 件高密板实测 |
| :--- | :---: | :--- | :--- |
| **[`native/pcb_turbo.cpp`](./native/pcb_turbo.cpp)** | `5,040 行` | 8 路 AVX-512（+ 标量回退）全板连续双精度间距审计 + 4 线程 `0.10 mm` 形态学铜颈预审（自动识别地/电源平面）+ `RadixHeap32` 模板 A\* + 八方向连续推挤松弛 | 全板连续间距 **`3.5 ms`**（`0` 违例）<br/>4 平面形态学铜颈 **`8.7 ms`** |
| **[`native/pcb_placer_turbo.cpp`](./native/pcb_placer_turbo.cpp)** | `2,167 行` | 16 路 AVX-512 功率障壁向量化 + `50 ns` 几何前置早拒门 + Top↔Bottom 翻面/互换多线程模拟退火 + 32×32 RUDY 拥塞图 | 50,000 次全冲突扫描 **`0.73 ms`**（**`6,850 万次/秒`**） |

详见 [native/README.md](./native/README.md)。

---

## 六、解耦架构与 18 条完整命令速查

所有核心能力按**高内聚、低耦合独立子包**拆分（核心审板/对账/布局/静态校验均 0 第三方依赖；多物理场 `physics` 与 `native/` C++20 按需可选，互不绑架）：

### 6.1 命令行总览（18 条命令）

| 命令 | 所属解耦模块 | 一句话用途 |
| :--- | :---: | :--- |
| `audit <path>` | `rules_gate` | 10 关离线几何 + DFM + 6-Hop 同构审计（支持 7 项板厂阈值覆盖） |
| `schdiff <eprj3>` | `sch_diff` | 离线原理图 `.esch2` ↔ PCB 逐脚网表双向对账 |
| `iso <path>` | `isomorphism` | 单独运行 G45 6-Hop 多通道重复电路同构证明 |
| `layout-check <path>` | `courtyard` | 50 ms 离线 L1 塑封体 + L2 纯黄框正向布局门禁，输出正交 `push` 推开向量 |
| `sim <path> -o lab.html` | `physics` *(可选 numpy/scipy)* | 4 求解器真实多物理场数值仿真（Laplace 压降 / 2.5D DELPHI 热场 / FDTD 电磁 / LTspice） |
| `report <path> -o <html>` | `report_builder` | 任意板卡生成零外链 10 关 + 阈值滑块交互体检报告 |
| `view3d <path> -o <html>` | `view3d_builder` | 任意板卡生成零外链 3D 悬空栈层炸开 + 网络高亮网页 |
| `bundle <path> -o <html>` | `bundler` | 导出零依赖 2D X-Ray 审板台（`--blank` 导出通用空白拖放版） |
| `native-audit <path>` | `native/` *(可选 C++20)* | 3.5 ms 跨平台 C++20 连续间距 + 铜颈审计（支持 `--gnd-net` / `--pwr-net`） |
| `lint <js_path>` | `eda_exec` | 5 ms 离线静态校验 JS 的 `eda.*` API 方法名（跑编辑器前消灭 AI 幻觉） |
| `invoke <script.js>` | `eda_exec` | 先自动 `lint`，再通过官方 `lceda-pro` 隔离执行脚本（默认只读副本，防误改） |
| `lcsc <query>` | `eda_exec` | 在线查询立创商城 C 编号/关键字的真符号、封装、引脚与 3D 模型 |
| `pack <eprj3> -o <dir>` | `eda_exec` | 从隔离副本导出 Gerber / BOM / CPL 生产包并核验 ZIP 魔数与 SHA-256 |
| `drc <eprj3>` | `lceda_bridge` | 在临时隔离副本上调用官方 `lceda-pro --headless` 原生 DRC |
| `studio` | `studio_server` | 启动本地交互式 2D X-Ray 审板 HTTP 服务（支持局域网平板） |
| `extract <path>` | `epcb_parser` | 导出底层精确解析几何、底层镜像校准焊盘与网表 JSON |
| `doctor` | `lceda_bridge` + `native` | 一次性检查官方 `lceda-pro` CLI 与 C++20 原生内核就绪状态 |
| `plan` *(垂直插件示例)* | `fc_planner` | 可扩展红黑榜选料顾问 + MCU 零冲突引脚规划示例（可按需换料表） |

### 6.2 仓库内置 4 套零隐私公开实板（克隆后直接复现）

<details>
<summary>🧪 <b>点此展开：涵盖电源模块 + 高密 6 层混合信号板 + 故障注入板 + 历史老板卡的实测复现命令</b></summary>

1. **案例 1：`examples/buck_40v3a_module`（40V/3A 同步降压电源模块 · 预期 `PASS` exit `0`）**
   ```bash
   jlc-xray-guard audit examples/buck_40v3a_module
   jlc-xray-guard schdiff examples/buck_40v3a_module
   ```
   实测：`16 件 / 40 焊盘 / 0E / 0W`，`audit ~14 ms`，`schdiff 40/40 脚一致`。

2. **案例 2：`examples/esc_4in1_6layer_65x65`（6 层 255 件高密功率混合信号压力测试板 · 预期 `PASS` exit `0`）**
   ```bash
   jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9
   jlc-xray-guard schdiff examples/esc_4in1_6layer_65x65
   ```
   实测：`255 件 / 860 焊盘 / 2,348 线 / 1,026 孔`，10 关全绿（`0E / 0W`），14 组多通道复用簇 **`411/412` 严格同构（1 脚板级共享测温显式豁免）**，`schdiff` 5 页 841 脚 0 差异；C++20 `native-audit` 连续间距 `0` 违例（`3.5 ms`）。

3. **案例 3：`examples/fault_injection_demo`（0-DRC 故障注入实战板 · 预期 `FAIL` exit `2`）**
   ```bash
   jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9
   jlc-xray-guard schdiff examples/fault_injection_demo
   ```
   实测精准拦截：
   - `[ERROR] GEOM-ORTHO-90 @ [25.4, 63.5]`（L1 独立 90° 游离拐角）
   - `[ERROR] ISO-6HOP @ [62.94, 72.82]`（单通道栅极电阻误连 GND 导致的 6-Hop 同构异常）
   - `[ERROR] SCH-PIN-NET-MISMATCH R_GH2U.2`（原理图与 PCB 网表不一致）

4. **案例 4：`examples/esc_single_40x40`（40×40 旧工艺对比板 · 真实召回验证 · 预期 `FAIL` exit `2`）**
   ```bash
   jlc-xray-guard audit examples/esc_single_40x40
   ```
   实测稳定召回：`2× GEOM-ORTHO-90`、`6× GEOM-ACUTE-TRAP`、`135× GEOM-NON-OCTILINEAR`、`83× GEOM-NARROW-TRACE`、`4× TOPO-DANGLING-STUB`、`18× GEOM-VIA-IN-PAD`。

**运行全套 44 项自动化单测**：
```bash
python -m unittest discover -s tests -v
```
</details>

<details>
<summary>📐 <b>点此展开：系统架构图与三行 Python SDK 调用示例</b></summary>

```mermaid
flowchart LR
    A[任意 EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .esch2] --> B[epcb_parser<br/>V3日志重放 · 底层镜像校准]
    A --> S[esch_parser<br/>.esch2 多节解析 · DSU网表]
    B --> C[rules_gate<br/>10条离线硬门禁 + 阈值覆盖]
    B --> N[native C++20 跨平台内核<br/>自动识地/电源面 · 3.5ms间距 · 铜颈]
    B --> D[isomorphism<br/>G45 6-Hop 多通道同构]
    B --> SD[sch_diff<br/>SCH vs PCB 逐脚双向对账]
    S --> SD
    B --> E[report / view3d / bundle / studio<br/>零外链交互看板 · 3D炸开 · 2D透视]
    A --> F[lceda_bridge<br/>临时隔离副本 + 官方原生 DRC]
    P[fc_catalog / fc_planner<br/>可扩展垂直选料插件示例] --> G
    C --> G[Unified CLI & Python SDK<br/>jlc-xray-guard]
    N --> G
    D --> G
    SD --> G
    E --> G
    F --> G
    G --> I[硬件工程师 / CI 流水线 / 任意 AI Agent<br/>见 AGENTS.md · 零插件直跑]
```

```python
from jlc_xray_guard import build_audit_report_html, build_view3d_html, run_board_audit

report = run_board_audit("examples/buck_40v3a_module")
print("AUDIT_PASS =", report["pass"], report["summary"])
build_audit_report_html("examples/buck_40v3a_module", output_path="out/report.html")
build_view3d_html("examples/esc_4in1_6layer_65x65", output_path="out/board3d.html")
```

深度架构与更多文档：[AGENTS.md](./AGENTS.md) ｜ [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) ｜ [docs/USAGE.md](./docs/USAGE.md) ｜ [docs/PROMPTS.md](./docs/PROMPTS.md) ｜ [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md) ｜ [native/README.md](./native/README.md)
</details>

---

## 七、验收对照表 & 开源协议

| 编号 | 验收目标 | 验证命令 | 实测结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 任意 `.eprj3`/`.epcb2` 无损解析与底层镜像旋转校准 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 255 件 / 860 焊盘 / 6 层，底层 16/16 焊盘 `0.000 mm` 对齐 | ✅ |
| T2 | 电源模块与 6 层高密板 10 关离线门禁零误报通过 | `jlc-xray-guard audit examples/buck_40v3a_module` | `0E / 0W`，退出码 `0`；6L 高密板 `411/412` 同构 `< 500 ms` | ✅ |
| T3 | 故障注入板与旧工艺板 10 关规则全召回精准拦截 | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 拦截 `GEOM-ORTHO-90` + `ISO-6HOP`，退出码 `2` | ✅ |
| T4 | 原理图 `.esch2` 只读解析 + SCH↔PCB 逐脚对账 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` | 黄金板 841 脚 0 误报；故障板精准命中错网，`< 800 ms` | ✅ |
| T5 | 任意板卡零外链交互报告 / 3D 栈层透视 / 2D 审板台导出 | `jlc-xray-guard report` / `view3d` / `bundle` | 3 块不同尺寸/层数实板端到端通过，外部 CDN 严格为 `0` | ✅ |
| T6 | 跨平台 C++20 + 多物理场 `sim` + 布局 `layout-check` + `lint/invoke` + 44 项单测 | `python -m unittest discover -s tests -v` | **44/44 全绿**；零外链多物理场 HTML、黄框 `push` 向量、API 静态防幻觉校验全部实测通过 | ✅ |

- **开源协议**：本项目基于 [MIT License](./LICENSE) 开源。
- **工程免责声明**：本工具提供的离线几何/DFM 门禁、6-Hop 同构证明、原理图对账与虚拟万用表均为辅助硬件审板手段；**生产发厂前仍须以嘉立创 EDA 原生 DRC 与打样实测结果为准**。
