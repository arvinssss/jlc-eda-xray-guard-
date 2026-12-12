<div align="center">

# 🔬 JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

### **发厂前，给你的嘉立创 PCB 做一次毫秒级「X 光透视」**
**把「传统 EDA 报 0-DRC，打回来一通电就炸管」的隐蔽缺陷，扼杀在发板之前。**

<p>
  <a href="https://arvinssss.github.io/jlc-eda-xray-guard-/"><img src="https://img.shields.io/badge/Live%20Demo-四合一在线审板台-EC4899?style=for-the-badge" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20零第三方依赖-38BDF8?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ Zero Deps" />
  <img src="https://img.shields.io/badge/C%2B%2B20-SIMD%20极速核%20(3.5ms)-F97316?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++20 SIMD" />
  <img src="https://img.shields.io/badge/EasyEDA%20Pro-v4.1.70%2B%20实测%20v4.1.128-10B981?style=for-the-badge" alt="EasyEDA Pro v4.1.128" />
  <img src="https://img.shields.io/badge/Tests-38%2F38%20Passing-22C55E?style=for-the-badge" alt="38/38 Passing" />
  <img src="https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge" alt="MIT License" />
</p>

> **🌐 免安装直接体验（纯浏览器本地运行 · 0 后端 · 0 上传 · 支持拖入你自己的 `.epcb2`/`.epro2`）：**
>
> **[🚀 打开四合一审板驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** &nbsp;｜&nbsp; **[🔬 2D 黄金板透视 (`#golden`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#golden)** &nbsp;｜&nbsp; **[🚨 0-DRC 故障实战拦截 (`#faulty`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#faulty)** &nbsp;｜&nbsp; **[🧊 3D 悬空电流动画 (`#3d`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#3d)** &nbsp;｜&nbsp; **[📊 10关体检 & C++20 看板 (`#report`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#report)**

<br/>

<img src="./docs/assets/hero_xray_chain_highlight.png" alt="JLC EDA X-Ray Guard — 6层255器件实板透视、同类链路4通道高亮与故障红框精确拦截" width="100%" />

</div>

> [!IMPORTANT]
> **为什么做这个工具？一句大白话：**
> 嘉立创 EDA 自带的 DRC 像「保安查证件」——它只查两根线碰没碰到、有没有飞线；但它**看不出你把第 2 路 MOS 的栅极错连到了 GND**，看不出**原理图改了脚但 PCB 忘同步**，也看不出**内层铺铜被过孔切出了一丝快烧断的细铜颈**。
>
> `jlc-eda-xray-guard` 直接绕过沉重的 GUI，**0.3 秒（纯 Python）或 3.5 毫秒（可选 C++20）**直读 `.eprj3` / `.epcb2` / `.esch2` 底层真几何，把硬件工程师打板前最容易翻车的 **原理图 → 布局 → 布线 → 铺铜** 全链路坑一次性拦干净。
>
> **全模型通用 · 零插件绑定**：不依赖 MCP、不绑定特定 IDE 或模型，任何工程师或 AI Agent 克隆仓库即可通过标准命令行直跑。参赛话题：`#嘉立创EDA AI生态热身赛`

---

## 一、大白话看懂：从原理图 → 布局 → 布线 → 铺铜，它到底帮你解决了什么？

```mermaid
flowchart LR
    S1["① 原理图 & 选料<br/>选对料 · 不错网"] --> S2["② PCB 布局<br/>摆得齐 · 不挡道"]
    S2 --> S3["③ PCB 布线<br/>抓 0-DRC 错连 · 灭硬伤"]
    S3 --> S4["④ 铺铜 & 发厂终审<br/>防铜颈孤岛 · 3D/万用表预演"]
```

### 1️⃣ 原理图 & 选料阶段 —— 「别踩停产老料坑，改完图不错网」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 挑芯片全靠翻旧帖子，一不小心用上精度飘或虚贵的过时料；画完 PCB 后又顺手改了一页原理图，结果忘了更新 PCB，**打板焊好才发现接错脚**。 | • **红黑榜选料 + 零冲突引脚规划（`plan`）**：好料标 `GOLD`、坑料标 `LEGACY/AVOID`，自动算出 43 脚零冲突分配表。<br/>• **离线原理图 ↔ PCB 逐脚对账（`schdiff`）**：不用打开 EDA，直读 `.esch2` 全部页面，把每个器件的每一只脚跟 PCB 焊盘逐一比对。 | **0.45 秒**对完 5 页原理图 + **841 个引脚**，多件、少件、漏同步、错网（如 `R_GH2U.2` 原理图是 `M2_GH_U` 而 PCB 是 `GND`）直接报出毫米坐标。 |

---

### 2️⃣ PCB 布局阶段 —— 「别把芯片摆死、别让功率管挡住信号路」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 密板子一放 200+ 颗器件，摆完才发现大功率 MOS 挡死了敏感控制线、QFN 旁边扇不出过孔、或者 4 路复用电路有一路摆歪了/极性摆反了。 | • **C++20 布局冲突求解内核（`pcb_placer_turbo`）**：把「元件重叠、丝印撞件、功率障壁、QFN 过孔货架、Top↔Bottom 翻面互换、32×32 拥塞热力图」全部量化求解。<br/>• **2×2 同步锁视角复用找茬（`studio` / `bundle`）**：把 4 路复用电路同比例尺切到四个窗格，缩放拖动完全同步。 | 冲突扫描速度达 **6,800 万次/秒**（50,000 次全检 **`0.73 ms`**）；四路布局对齐与丝印/极性反接肉眼 **1 秒定位**。 |

---

### 3️⃣ PCB 布线阶段 —— 「专治『0-DRC 却上电炸管』和各种走线硬伤」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| **最要命的痛点**：四合一电调或电源板跑嘉立创原生 DRC 报 **0 错误**，焊好上电「啪」一声烧管——只因为 CH2 某颗 4.7Ω 电阻一端错连了 GND。此外还有 90° 游离拐角、锐角酸蚀陷阱、过细走线、悬空天线死端、细脚盘中孔吸锡虚焊。 | • **10 道离线硬门禁（`audit`）**：一次性拦住 90° 拐角、锐角、非八方向、窄线、同网叠线、悬空死端、过孔环宽/孔壁距、板边净距、盘中孔，并支持命令行按不同板厂改门槛。<br/>• **G45 6-Hop 同类链路同构（`iso`）**：穿透 6 级阻容/二极管/MOS 自动比对多通道电路，揪出所有 0-DRC 单路错连。<br/>• **C++20 连续间距审计 & 八方向推挤（`native-audit` / `pcb_turbo`）**：纯自研几何求解（**绝不依赖黑盒自动布线器**）。 | 6 层 255 器件（2,348 段线 + 1,026 过孔）纯 Python 全套 10 关仅 **`~0.3 秒`**，C++20 全板连续双精度间距审计仅 **`3.5 ms`**。 |

---

### 4️⃣ 铺铜 & 发厂终审阶段 —— 「内层铜皮别蚀断，打板前先在电脑里『通电测一遍』」

| 以前有多痛（大白话） | 本工具怎么帮你解决 | 实测效果 |
| :--- | :--- | :--- |
| 内层 GND / 电源平面被密密麻麻的过孔切成了「孤岛」或「一丝细铜颈」，大电流一冲直接烧黑板子；发板前也没法真拿万用表测阻值和通断。 | • **C++20 4 线程 `0.10 mm` 形态学铜颈预审**：自动对 4 个内层/底层铜皮做形态学腐蚀，提前暴露孤岛和脆弱细铜颈。<br/>• **任意板卡 3D 悬空 Z 轴炸开透视（`view3d`）**：把多层铜皮在空中拉悬浮，点击任意网络看 3D 脉冲流穿孔走向。<br/>• **冷态虚拟数字万用表（DMM）+ 官方隔离 DRC（`drc`）**：发厂前在浏览器里模拟表笔测阻值/二极管压降，并在 `%TEMP%` 副本上调用官方 `lceda-pro` 做最终原生 DRC 盖章（绝不污染原工程）。 | 4 层平面 `0.10 mm` 形态学预审仅 **`8.7 ms`**；双击单个 HTML 即可在电脑/平板上逐脚打卡过关终审。 |

---

## 二、傻瓜式 3 步上手教程（小白 1 分钟学会）

> [!TIP]
> **第 0 招（什么都不装，3 秒就能试）：**
> 直接点开 **[在线四合一演示台](https://arvinssss.github.io/jlc-eda-xray-guard-/)** → 左上角支持直接把你电脑里的 **`.epcb2` 或 `.epro2` 拖进浏览器**，文件完全在本地内存解析，不上传任何服务器，立刻看透视、亮链路、测万用表！

### ✅ 第 1 步：下载并安装（只要装过 Python 3.10+，无需任何第三方包）

```bash
git clone https://github.com/arvinssss/jlc-eda-xray-guard-.git
cd jlc-eda-xray-guard-
pip install -e .
```

<details>
<summary>💡 <b>不想执行 pip install？点此看免安装直跑命令（Windows / Mac / Linux）</b></summary>

- **Windows PowerShell**：
  ```powershell
  $env:PYTHONPATH = "$PWD\src"
  py -X utf8 -m jlc_xray_guard --help
  ```
- **Linux / macOS**：
  ```bash
  PYTHONPATH=src python3 -m jlc_xray_guard --help
  ```
- **可选加速（编译 C++20 极速引擎，解锁 3.5 ms 间距审计，不编也能 100% 用纯 Python）**：
  ```bash
  python3 native/build.py        # Linux / macOS (.so / .dylib)
  py -X utf8 native/build.py     # Windows (.dll)
  ```
</details>

---

### ✅ 第 2 步：记住这 5 句「傻瓜命令」，照抄就能给任意板子体检

把下面的 `<板子路径>` 换成你的嘉立创工程文件夹（`.eprj3` 目录）、`.epcb2` 或 `.epro2` 文件即可（下面直接用仓库自带的公开样例示范）：

```bash
# ① 一键跑完 10 道硬门禁（查 90°拐角 / 窄线 / 悬空 / 环宽 / 边距 / 盘中孔 / 6-Hop 多路错连）
jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9

# ② 离线核对「原理图 vs PCB」每一只脚有没有漏画或接错网（不用开 EDA 软件）
jlc-xray-guard schdiff examples/fault_injection_demo

# ③ 一键生成「交互式 10 关体检网页」（带板厂工艺阈值滑块，双击浏览器打开）
jlc-xray-guard report examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 -o out/report.html

# ④ 一键生成「通用 3D 悬空栈层透视网页」（任意板卡 Z 轴炸开看穿层 + 点网络看脉冲流）
jlc-xray-guard view3d examples/esc_4in1_6layer_65x65 -o out/board3d.html

# ⑤ 一键生成「2D X-Ray 审板台网页」（同类链路高亮 + 逐脚过关打卡 + 2×2 找茬 + 虚拟万用表）
jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/studio.html
```

#### 🚦 看懂结果只需看 3 个红绿灯（统一退出码）

| 退出码 | 含义（大白话） | 下一步干嘛 |
| :---: | :--- | :--- |
| 🟢 **`0`** | **全绿过关（PASS）** | 没有 ERROR 级硬伤，放心进入下一步 / 发厂。 |
| 🔴 **`2`** | **抓到真缺陷（FAIL）** | 直接按输出的 **`rule_id` + 毫米坐标 `[x, y]` + 修复建议** 回 EDA 定点修改。 |
| 🟡 **`4`** | **可选组件未装（UNKNOWN / NOT_BUILT）** | 比如本机没装 `lceda-pro` 或还没编 C++20 核；工具**绝不假装通过**，如实提示。 |

---

### ✅ 第 3 步：懒得敲命令？直接把下面这段话发给「任意 AI 编程工具」

仓库根目录已按跨模型标准内置 **[AGENTS.md](./AGENTS.md)** 与 **[skill/SKILL.md](./skill/SKILL.md)**。无论你用 **Claude Code / Cursor / Codex / DeepSeek / Qwen / Trae / OpenCode / Antigravity**，零插件、零配置，直接复制发送：

```text
请先读仓库根目录的 AGENTS.md，然后对我的嘉立创工程 <你的工程路径> 做一次打板前只读全面体检：
1. 跑 `jlc-xray-guard audit <路径> --json` 检查全部 10 道几何/DFM/6-Hop 门禁（不要擅自加 --allow-diff）；
2. 若有原理图，跑 `jlc-xray-guard schdiff <路径> --json` 核对每一只脚的网表；
3. 导出 `out/report.html`、`out/board3d.html` 和 `out/studio.html` 三份零外链离线报告；
4. 按「致命 ERROR（附毫米坐标和改法）→ WARN 警告 → 过关总结 → 报告路径」给我清楚汇报。
```

> 更多场景提示词（查 0-DRC 错连 / 按严苛板厂改门槛 / 现加一条自定义检查规则）见 [docs/PROMPTS.md](./docs/PROMPTS.md)。

---

## 三、直观看看：同类链路高亮 · 逐脚过关 · 10 关硬门禁长什么样？

<p align="center">
  <img src="./docs/assets/chain_isomorphism_flow.png" alt="6-Hop 同类链路穿透比对与交互式 X-Ray 审板台五大核心能力" width="100%" />
</p>

<p align="center">
  <img src="./docs/assets/audit_gate_dashboard.png" alt="10 关离线硬门禁过关全景矩阵与单核纯 Python 毫秒级耗时拆解" width="100%" />
</p>

| 审查能力 | 传统 EDA 原生 DRC | 人工 2D 逐层核查 | **JLC EDA X-Ray Guard** |
| :--- | :---: | :---: | :--- |
| **同类链路 6-Hop 同构（抓 0-DRC 炸管）** | ❌ 查不出来 | ⚠️ 极易漏看阻容值/换层 | ✅ **16 ms 穿透 6 跳无源件，秒级锁死错连坐标** |
| **原理图 ↔ PCB 逐脚网表对账 (`schdiff`)** | ❌ 漏同步难察觉 | ⚠️ 百脚以上几乎不可行 | ✅ **直读 `.esch2`，841 脚 0 误报，约 `0.45 s`** |
| **10 道离线 DFM/几何硬门禁 + 阈值覆盖** | ⚠️ 缺 R1/G43/美学门禁 | ❌ 无法量化复现 | ✅ **10 条硬规则 + 7 个板厂阈值 CLI 覆盖** |
| **2×2 同比例尺复用找茬 & 虚拟万用表** | ❌ 无 | ❌ 来回拖拽易看花眼 | ✅ **四通道锁视角对比 + 发厂前冷态测阻值/压降** |
| **任意板卡 3D 悬空 Z 轴炸开 (`view3d`)** | ⚠️ 仅静态 3D 外观 | ❌ 看不见内层钻孔走向 | ✅ **1 秒生成 60 FPS 3D 炸开图 + 任意网络脉冲流** |
| **纯 Python / C++20 速度 & AI 闭环成本** | 🐢 启动重载 `3–10 s` | 🐢 小时级 | ⚡ **Python `13–315 ms` / C++20 `3.5 ms`，0 插件开销** |

---

## 四、10 道硬门禁清单 & 跨平台 C++20 加速内核

<details open>
<summary><b>🛡️ 点此展开 / 折叠：10 道离线硬门禁默认基线（默认 JLC 6 层 1 oz，CLI 可按板厂随时覆盖）</b></summary>

| # | 规则 ID | 分类 | 级别 | 大白话判据与默认门槛 | CLI 覆盖参数 |
| :-: | :--- | :---: | :---: | :--- | :--- |
| 1 | `GEOM-ORTHO-90` | 几何 | `ERROR` | 游离 90° 死拐角（自动放行焊盘/过孔/铜条锚点与合法八方向 Y/T 分叉） | — |
| 2 | `GEOM-ACUTE-TRAP` | 几何 | `WARN` | `< 78°` 锐角交汇（蚀刻药水滞留、酸蚀陷阱风险） | — |
| 3 | `GEOM-NON-OCTILINEAR` | 几何 | `ERROR` | 非 `0° / 45° / 90°` 歪斜走线（内置 `5 µm` 吸附防误报） | `--snap-eps` |
| 4 | `GEOM-NARROW-TRACE` | DFM | `W / E` | 走线太细：`< 0.127 mm` 告警 / `< 0.090 mm` 阻断 | `--min-trace-warn` / `--min-trace-error` |
| 5 | `TOPO-SAME-NET-OVERLAP` | 拓扑 | `WARN` | 同层同网重复叠线 `> 0.020 mm` | `--same-net-overlap` |
| 6 | `TOPO-DANGLING-STUB` | 拓扑 | `WARN` | G43 悬空死端线头（严格校验同网焊盘/过孔/铜皮/线段 T 接） | — |
| 7 | `GEOM-VIA-ANNULAR-WALL` | DFM | `ERROR` | 过孔铜环 `< 0.075 mm` 或邻孔钻孔壁距 `< 0.300 mm`（防破孔） | `--via-annular` / `--via-wall` |
| 8 | `GEOM-EDGE-CLEARANCE` | DFM | `ERROR` | 铜皮/过孔/旋转焊盘距板框 `< 0.300 mm`（防 V-cut 切伤漏铜） | `--edge-clearance` |
| 9 | `GEOM-VIA-IN-PAD` | DFM | `ERROR` | R1 盘中孔禁令：细间距小焊盘禁打裸过孔（防回流焊吸锡虚焊） | — |
| 10 | `ISO-6HOP` | 拓扑 | `ERROR` | G45 6-Hop 多路复用同类链路同构（`FATAL GED > 0` 立即拦截） | `--allow-diff` / `--depth` |

</details>

### ⚡ 可选跨平台 C++20 加速内核（`native/` · 7,207 行手写 C++20 · Windows / Linux / macOS）

纯 Python 不编译任何代码即可运行全部核心功能；编译可选 `native/` 后（标准 C++20 `std::thread`，自动生成 `.dll` / `.so` / `.dylib`，非 AVX-512 CPU 自动走标量降级），解锁微秒/毫秒级物理求解：

| C++20 特化引擎 | 代码规模 | 解决的核心硬计算问题 | 6 层 255 件实板实测 |
| :--- | :---: | :--- | :--- |
| **[`native/pcb_turbo.cpp`](./native/pcb_turbo.cpp)** | `5,040 行` | 8 路 AVX-512（+ 标量回退）全板连续双精度间距审计 + 4 线程 `0.10 mm` 形态学铜颈预审 + `RadixHeap32` 模板 A\* + 八方向连续推挤松弛 | 全板连续间距 **`3.5 ms`**（`0` 违例）<br/>4 平面形态学铜颈 **`8.7 ms`** |
| **[`native/pcb_placer_turbo.cpp`](./native/pcb_placer_turbo.cpp)** | `2,167 行` | 16 路 AVX-512 功率障壁向量化 + `50 ns` 几何前置早拒门 + Top↔Bottom 翻面/互换多线程模拟退火 + 32×32 RUDY 拥塞图 | 50,000 次全冲突扫描 **`0.73 ms`**（**`6,850 万次/秒`**） |

详见 [native/README.md](./native/README.md)。

---

## 五、完整 12 条命令速查 & 4 套公开实板复现

### 5.1 命令行总览

| 命令 | 一句话用途 | 示例 |
| :--- | :--- | :--- |
| `audit <path>` | 10 关离线几何 + DFM + 6-Hop 同构审计（支持 7 项阈值覆盖） | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` |
| `schdiff <eprj3>` | 离线原理图 `.esch2` ↔ PCB 逐脚网表双向对账 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` |
| `iso <path>` | 单独运行 G45 6-Hop 多路同类链路同构证明 | `jlc-xray-guard iso examples/fault_injection_demo --allow-diff U_M*.9` |
| `report <path> -o <html>` | 任意板卡生成零外链 10 关 + 阈值滑块交互体检报告 | `jlc-xray-guard report examples/esc_4in1_6layer_65x65 -o out/report.html` |
| `view3d <path> -o <html>` | 任意板卡生成零外链 3D 悬空栈层炸开 + 网络高亮网页 | `jlc-xray-guard view3d examples/esc_4in1_6layer_65x65 -o out/board3d.html` |
| `bundle <path> -o <html>` | 导出零依赖 2D X-Ray 审板台（`--blank` 导出空白拖放版） | `jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/studio.html` |
| `native-audit <path>` | 运行可选 C++20 连续间距 + 4 平面形态学铜颈审计 | `jlc-xray-guard native-audit examples/esc_4in1_6layer_65x65 --json` |
| `drc <eprj3>` | 在临时隔离副本上调用官方 `lceda-pro --headless` 原生 DRC | `jlc-xray-guard drc examples/buck_40v3a_module --json` |
| `studio` | 启动本地交互式 2D X-Ray 审板 HTTP 服务（支持局域网平板） | `jlc-xray-guard studio --root examples --port 8765` |
| `plan` | 飞控红黑榜选料顾问 + STM32F405 43 脚零冲突架构规划 | `jlc-xray-guard plan --catalog` / `jlc-xray-guard plan --json` |
| `extract <path>` | 导出底层精确解析几何、底层镜像校准焊盘与网表 JSON | `jlc-xray-guard extract examples/buck_40v3a_module -o out/board.json` |
| `doctor` | 一次性检查官方 `lceda-pro` CLI 与 C++20 原生内核就绪状态 | `jlc-xray-guard doctor` |

### 5.2 仓库内置 4 套零隐私公开实板（克隆后直接复现）

<details>
<summary>🧪 <b>点此展开：4 套公开脱敏工程（2 组全绿正例 + 2 组真实拦截负例）实测命令与输出</b></summary>

1. **案例 1：`examples/buck_40v3a_module`（降压电源模块 · 预期 `PASS` exit `0`）**
   ```bash
   jlc-xray-guard audit examples/buck_40v3a_module
   jlc-xray-guard schdiff examples/buck_40v3a_module
   ```
   实测：`16 件 / 40 焊盘 / 0E / 0W`，`audit ~14 ms`，`schdiff 40/40 脚一致`。

2. **案例 2：`examples/esc_4in1_6layer_65x65`（6 层 255 件四合一电调黄金板 · 预期 `PASS` exit `0`）**
   ```bash
   jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9
   jlc-xray-guard schdiff examples/esc_4in1_6layer_65x65
   ```
   实测：`255 件 / 860 焊盘 / 2,348 线 / 1,026 孔`，10 关全绿（`0E / 0W`），14 组复用簇 **`411/412` 严格同构（1 脚共享 NTC 显式豁免）**，`schdiff` 5 页 841 脚 0 差异；C++20 `native-audit` 连续间距 `0` 违例（`3.5 ms`）。

3. **案例 3：`examples/fault_injection_demo`（0-DRC 故障注入实战板 · 预期 `FAIL` exit `2`）**
   ```bash
   jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9
   jlc-xray-guard schdiff examples/fault_injection_demo
   ```
   实测精准拦截：
   - `[ERROR] GEOM-ORTHO-90 @ [25.4, 63.5]`（L1 独立 90° 游离拐角）
   - `[ERROR] ISO-6HOP @ [62.94, 72.82]`（CH2 栅极 `R_GH2U.2` 误连 GND 导致的 6-Hop 同构崩溃）
   - `[ERROR] SCH-PIN-NET-MISMATCH R_GH2U.2`（原理图 `M2_GH_U` vs PCB `GND`）

4. **案例 4：`examples/esc_single_40x40`（历史 40×40 单路电调 · 真实老板卡召回对照 · 预期 `FAIL` exit `2`）**
   ```bash
   jlc-xray-guard audit examples/esc_single_40x40
   ```
   实测稳定召回：`2× GEOM-ORTHO-90`、`6× GEOM-ACUTE-TRAP`、`135× GEOM-NON-OCTILINEAR`、`83× GEOM-NARROW-TRACE`、`4× TOPO-DANGLING-STUB`、`18× GEOM-VIA-IN-PAD`。

**运行全套 38 项自动化单测**：
```bash
python -m unittest discover -s tests -v
```
</details>

<details>
<summary>📐 <b>点此展开：系统架构图与三行 Python SDK 调用示例</b></summary>

```mermaid
flowchart LR
    A[EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .esch2] --> B[epcb_parser<br/>V3日志重放 · 底层镜像校准]
    A --> S[esch_parser<br/>.esch2 多节解析 · DSU网表]
    B --> C[rules_gate<br/>10条离线硬门禁 + 阈值覆盖]
    B --> N[native C++20 跨平台内核<br/>3.5ms间距 · 8.7ms铜颈 · 布局]
    B --> D[isomorphism<br/>G45 6-Hop 同类链路同构]
    B --> SD[sch_diff<br/>SCH vs PCB 逐脚双向对账]
    S --> SD
    B --> E[report / view3d / bundle / studio<br/>零外链交互看板 · 3D炸开 · 2D透视]
    A --> F[lceda_bridge<br/>临时隔离副本 + 官方原生 DRC]
    P[fc_catalog / fc_planner<br/>红黑榜选料 + 43脚0冲突规划] --> G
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

report = run_board_audit("examples/esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
print("AUDIT_PASS =", report["pass"], report["summary"])
build_audit_report_html("examples/esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"}, output_path="out/report.html")
build_view3d_html("examples/esc_4in1_6layer_65x65", output_path="out/board3d.html")
```

深度架构与更多文档：[AGENTS.md](./AGENTS.md) ｜ [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) ｜ [docs/USAGE.md](./docs/USAGE.md) ｜ [docs/PROMPTS.md](./docs/PROMPTS.md) ｜ [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md) ｜ [native/README.md](./native/README.md)
</details>

---

## 六、验收对照表 & 开源协议

| 编号 | 验收目标 | 验证命令 | 实测结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 无损解析 `.eprj3`/`.epcb2` 与底层镜像旋转精确校准 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 255 件 / 860 焊盘 / 6 层，底层 16/16 焊盘 `0.000 mm` 对齐 | ✅ |
| T2 | 6 层黄金板 10 关离线硬门禁 + 6-Hop 同构零误报通过 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9` | `0E / 0W`，`411/412` 同构，`< 500 ms`，退出码 `0` | ✅ |
| T3 | 故障注入板与旧板 10 关规则全召回精准拦截 | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 拦截 `GEOM-ORTHO-90` + `ISO-6HOP`，退出码 `2` | ✅ |
| T4 | 原理图 `.esch2` 只读解析 + SCH↔PCB 逐脚对账 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` | 黄金板 841 脚 0 误报；故障板精准命中 `R_GH2U.2`，`< 800 ms` | ✅ |
| T5 | 任意板卡零外链交互报告 / 3D 栈层透视 / 2D 审板台导出 | `jlc-xray-guard report` / `view3d` / `bundle` | 3 块实板端到端通过，外部 CDN 链接严格为 `0` | ✅ |
| T6 | 跨平台 C++20 加速核 + 官方 `lceda-pro` 隔离桥接 + 38 项单测 | `python -m unittest discover -s tests -v` | **38/38 全绿**；`x86-64` 标量回退与本机 AVX-512 均零告警编译 | ✅ |

- **开源协议**：本项目基于 [MIT License](./LICENSE) 开源。
- **工程免责声明**：本工具提供的离线几何/DFM 门禁、6-Hop 同类链路同构证明、原理图对账与虚拟万用表均为辅助硬件审板手段；**生产发厂前仍须以嘉立创 EDA 原生 DRC 与打样实测结果为准**。
