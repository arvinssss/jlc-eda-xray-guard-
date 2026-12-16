<div align="center">

# 🔬 JLC EDA X-Ray Guard (`jlc-eda-xray-guard`)

### **嘉立创 EDA 专业版全链路 PCB 透视审计、多物理场仿真与活体自动化引擎**
**面向电源模块 · 单片机/FPGA · 多串 BMS · 工业采集 · 功率驱控通用 —— 将「隐性断铜、0-DRC 错连与发厂前返工」拦截在打板之前。**

<p>
  <a href="https://arvinssss.github.io/jlc-eda-xray-guard-/"><img src="https://img.shields.io/badge/Live%20Demo-五合一在线审板与仿真台-EC4899?style=for-the-badge" alt="Live Demo" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20核心零依赖-38BDF8?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+ Zero Deps" />
  <img src="https://img.shields.io/badge/C%2B%2B20-跨平台%20SIMD%20(3.5ms)-F97316?style=for-the-badge&logo=cplusplus&logoColor=white" alt="C++20 SIMD" />
  <img src="https://img.shields.io/badge/EasyEDA%20Pro-v4.1%20活体双向联动-0EA5E9?style=for-the-badge" alt="EasyEDA Pro v4.1 Live Sync" />
  <img src="https://img.shields.io/badge/Tests-60%2F60%20Passing-22C55E?style=for-the-badge" alt="60/60 Passing" />
  <img src="https://img.shields.io/badge/License-MIT-64748B?style=for-the-badge" alt="MIT License" />
</p>

> **🌐 免安装在线体验（纯浏览器本地解析 · 0 后端 · 0 上传 · 支持直接拖入 `.epcb2` / `.epro2`）：**
>
> **[🚀 五合一驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)** &nbsp;｜&nbsp; **[🔬 2D 透视台 (`#golden`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#golden)** &nbsp;｜&nbsp; **[🚨 0-DRC 故障拦截 (`#faulty`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#faulty)** &nbsp;｜&nbsp; **[🧊 3D 电流动画 (`#3d`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#3d)** &nbsp;｜&nbsp; **[📊 门禁看板 (`#report`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#report)** &nbsp;｜&nbsp; **[🌡️ 多物理场实算 (`#sim`)](https://arvinssss.github.io/jlc-eda-xray-guard-/#sim)**

<br/>

<img src="./docs/assets/hero_xray_chain_highlight.png" alt="JLC EDA X-Ray Guard — 6层255器件实板透视、同类链路4通道高亮与故障红框精确拦截" width="100%" />

<table>
  <tr>
    <td align="center" width="25%"><h3>⚡ 15 道离线门禁</h3><sub>纯 Python &lt; 0.5s 全板体检<br/>物理断铜 · 间距 · 6-Hop 同构</sub></td>
    <td align="center" width="25%"><h3>🔗 嘉立创 v4.1 活体联动</h3><sub>审板台双向同步 · 8 项官方 API<br/>标错 · 分屏 · 丝印/贴标 · 地孔 · 痛板</sub></td>
    <td align="center" width="25%"><h3>🌡️ 4 大物理场实算</h3><sub>2.5D 热 · FDTD 电磁 · Laplace 压降<br/>本机 LTspice · 零外链实验台</sub></td>
    <td align="center" width="25%"><h3>🤖 全模型 · 21 命令</h3><sub>零第三方强制依赖 · 跨平台<br/>内置 AGENTS.md · 提示词即用</sub></td>
  </tr>
</table>

</div>

> [!IMPORTANT]
> **项目核心价值：深度赋能嘉立创 EDA 专业版，补齐传统单引擎 DRC 的 4 大盲区**
> 传统单一 DRC 主要检查表层几何碰撞与飞线；但在高密度、多通道与大功率板卡中，仍有四类高频痛点难以仅靠静态检查解决：**① 多相电源/BMS/驱控板的「0-DRC 单路错连」**；**② 原理图改引脚后漏同步 PCB 与热焊盘断铜孤岛**；**③ 铜皮热温升、细铜颈与跨分割 EMI 量化预演**；**④ 与嘉立创 EDA 桌面端打通毫秒级标错、分屏定位、丝印整理与发厂总闸门**。
>
> `jlc-eda-xray-guard`（实测适配嘉立创 EDA 专业版 `v4.1.70+` / `v4.1.128`）直读 `.eprj3` / `.epcb2` / `.esch2` / `.epro2` 底层真几何，并深度桥接官方 `lceda-pro` CLI 与活体会话 API，打通 **原理图逐脚对账 → 正向布局黄框门禁 → 15 道离线电气/几何硬门禁 → 6 维布局布线卓越度审查（不过关重头来）→ 多物理场数值仿真 → 嘉立创活体自动化与投板总闸门** 的完整工程闭环（坚持正向工程纪律，禁用传统自动布局布线、一键黑盒端到端生成及在烂底子上局部打补丁）。参赛话题：`#嘉立创EDA AI生态热身赛`

---

## 一、全行业通用能力矩阵

底层解析、15 道离线硬门禁、多通道 6-Hop 同构、正向布局校验与多物理场求解 **100% 行业无关**，自动适配 1–8 层及以上任意尺寸板卡（可选 C++20 铺铜审计自动识别 `GND/PGND/AGND` 及 `+3V3/+5V/VIN/VOUT/VBAT` 等任意电源平面）：

| 应用领域 | 传统单引擎易遗漏风险 | 本项目核心拦截与分析能力 |
| :--- | :--- | :--- |
| **⚡ 高端电源 / 多相 VRM / Buck-Boost / GaN** | 多相单路错网；高压/栅驱走线加粗导致净距退化；大电流细铜颈与热失控 | `audit` 物理断铜与高压净距 + `iso` 多相查错 + `sim` 实算温升/压降/EMI/SPICE + `native-audit` 查铜颈 |
| **🧠 单片机 / STM32 / ESP32 / FPGA 核心板** | 百脚原理图改线漏同步；晶振/USB 悬空死端；QFN 细间距盘中孔吸锡 | `schdiff` 0.45s 逐脚对账 + `audit` 15 关硬门禁 + `layout-check` 黄框防撞 + `view3d` 3D 栈层炸开 |
| **🔋 锂电 BMS 保护板（6S–24S）** | 十余串均衡与采样高度复用，单串错阻或漏线却显示 0-DRC | `iso` 6-Hop 毫秒级全串同构证明 + `2×2` 锁视角多通道同步比对 |
| **🏭 工业 PLC / 多路 ADC / 隔离接口 / 功放** | 多路光耦/TVS/运放前端偶发少件、接反或极性偏移 | `iso` 跨无源件穿透定位 + 2D X-Ray 同类链路同亮 + 逐脚打卡审板 |
| **⚙️ 电机驱控 / 伺服 / 混合信号功率板** | 同时叠加高密多层、大电流平面、高频开关与多路模拟采样 | 仓库内置 **DC-DC 电源模块** 与 **6 层 255 器件功率板** 等 4 套公开脱敏基准工程，开箱复现 |

---

## 二、全流程五段式工程闭环

```mermaid
flowchart LR
    S1["① 原理图对账与查料<br/>schdiff · lcsc · lint"] --> S2["② 正向布局门禁<br/>layout-check · 2×2找茬"]
    S2 --> S3["③ 15道离线硬门禁<br/>断铜 · 净距 · 6-Hop同构"]
    S3 --> S4["④ 仿真与透视审板<br/>sim · view3d · 2D X-Ray"]
    S4 --> S5["⑤ 嘉立创活体自动化<br/>标错 · 分屏 · 丝印 · 总闸门"]
```

| 研发阶段 | 核心工程挑战 | 对应模块与命令 | 基准板卡实测指标 |
| :--- | :--- | :--- | :--- |
| **1️⃣ 原理图与查料** | 原理图改引脚后漏同步 PCB；同引脚重复焊盘网络冲突；AI 编写脚本误用不存在的 `eda.*` API | `schdiff`（直读 `.esch2` 逐脚对账）<br/>`lcsc`（立创真料查询）· `lint`（API 静态校验） | **0.45 s** 完成 5 页原理图 **841 脚**逐脚核验；**5 ms** 离线拦截虚构 API |
| **2️⃣ 正向布局与卓越度门禁** | 高密板摆件撞件、主控朝向摆反引发绕线死锁、差分/ESD 反折与内层参考面切碎 | `layout-check`（L1/L2 纯黄框 + `push` 向量）<br/>`quality`（6 维卓越度审查 · 与 `layout-check` 严格一致，不过关熔断重头来） | `buck` 全项 **`100.0 (S)`** 放行；6 层电调纯走线 **`97.4 (S)`**；结构烂板 **`< 1.2 s`** 判 `REBUILD_FROM_ZERO` |
| **3️⃣ 15 道离线硬门禁** | 物理断铜孤岛、异网短路、高压/电源轨间距不足、钻孔干涉、90°/锐角/窄线/盘中孔、0-DRC 多路错连 | `audit`（15 道规则 + 9 项板厂阈值覆盖）<br/>`iso`（6-Hop 同构）· `native-audit`（C++20 核） | 完整恢复 **315 根**热焊盘辐条；6 层 255 件全检 **`< 0.5 s`**（C++20 连续间距 **`3.5 ms`**） |
| **4️⃣ 多物理场与透视** | 内层铜皮压降与温升难预估；地平面跨分割 EMI 难量化；发厂前缺乏可视化透视与冷态测板 | `sim`（2.5D 热 / 2D FDTD / Laplace 压降 / LTspice）<br/>`report` / `view3d` / `bundle` / 虚拟万用表 | 电源板热求解能量误差 **`0.0%`**（加 18 热孔结温 `162.4°C → 98.3°C`）；跨分割 EMI 量化 **`+14.2 dB`** |
| **5️⃣ 嘉立创活体联动与收尾神器** | 离线报告与画布割裂；密板丝印杂乱、接插件漏标引脚；手动补 GND 屏蔽过孔耗时；想要零 DRC 沉金艺术痛板 | `studio`（双向实时同步）<br/>`do`（自然语言直控）· `finish`（4 项瑞士军刀收尾工具）· `pack` | 标错/分屏/丝印 V2/排针贴标/地孔阵/沉金痛板均在 **`< 1 s`** 完成且**原生 DRC `0` 违例 + 单次 `Ctrl+Z` 撤销** |

---

## 三、嘉立创 EDA 专业版 v4.1 活体自动化与双向联动

依托嘉立创 EDA 专业版官方 `lceda-pro` 会话与原生 API，本项目实现**审板台与嘉立创客户端的双向实时协同**，并提供 **5 项开箱即用的活体自动化能力**（内置会话持久化缓存、失效自动重连与单次 IPC 重试，全程禁用自动布线）：

### 1. EasyEDA Pro ⇄ 2D X-Ray 审板台双向实时同步（`jlc-xray-guard studio`）
- **审板台 → 嘉立创**：点击器件或网络即时在嘉立创窗口居中聚焦；支持一键无损隐藏/恢复铺铜（基于官方 `beginCommandGroup` + `PCB_PrimitivePoured.delete`，仅隐藏已灌注铜皮、完整保留铺铜框且不脏磁盘，约 `150 ms` 无损撤销恢复）；支持器件微调（`±0.2 mm` / 旋转 `90°`）安全写回。
- **嘉立创 → 审板台**：在嘉立创点选器件可一键拉取同步至审板台；在嘉立创按 `Ctrl + S` 保存后，审板台通过 `1.6 s` ETag 检测自动热刷新真几何，完整保留当前缩放视角、图层开关与选中状态。

### 2. 八大嘉立创官方 API 活体自动化 & 发厂前收尾瑞士军刀（`jlc-xray-guard do` / `finish` / 审板台工具栏）

| 活体自动化引擎 | 核心官方 API 与机制 | 解决的真实研发痛点 |
| :--- | :--- | :--- |
| **🔴 ① 画布红笔标错 / 一键清标**<br/>`ANNOTATE_ERRORS` / `CLEAR_MARKERS` | `DMT_EditorControl.generateIndicatorMarkers`（自动换算 PCB `mil` 坐标） | 直接在嘉立创画布上为离线 `P0` 缺陷绘制霓虹红靶心十字标，定位零偏差、一键清零、绝不污染工程文件 |
| **⚡ ② 原理图 ⇄ PCB 自动分屏 + 交叉高亮**<br/>`SPLIT_SCH_PCB` / `MERGE_SPLIT` | `createSplitScreen('vertical')` + `doCrossProbeSelect` | 一句话自动左右分屏打开对应原理图页与 PCB，并同步高亮聚焦目标位号与网络，支持一键合并单屏 |
| **🔦 ③ 多层板单层灰阶 X-Ray 透视**<br/>`XRAY_LAYER` | `pcb_Layer.setInactiveLayerDisplayMode(1)` + `setInactiveLayerTransparency(75)` | 将非目标铜层一键切换为半透明灰阶背景，精准聚焦任意顶/底/内电层走线与铜皮，一键恢复 |
| **✨ ④ 大厂级丝印排版 V2（全量 / 极简双模）**<br/>`TIDY_SILKSCREEN` / `finish silk` | `finishing.py` 几何引擎 + `PCB_PrimitiveAttribute` 原子组 | 统一紧凑字高（`0.76–0.92 mm / 0.15 mm` 居中）、自动避让裸铜焊盘与板边、共线阻容阵列基准线对齐，支持一键隐藏密板 `0402/0603` 阻容丝印（`dense_minimal`），**单次 `Ctrl + Z` 完整撤销** |
| **📌 ⑤ 接插件 / 排针引脚功能自动贴标**<br/>`LABEL_CONNECTOR_PINS` / `finish pin-labels` | 读取连接器焊盘网络智能缩写（`5V / G / TX1 / RX1 / DIO / CLK / CAM / VTX / M1..M4`）+ `PCB_PrimitiveString.create` | 按引脚间距自动在板内安全侧齐整生成功能丝印，杜绝焊接和飞线调试时反查原理图插错线，**单次 `Ctrl + Z` 撤销** |
| **🕳️ ⑥ 零碰撞 GND 法拉第屏蔽 & 地过孔阵**<br/>`STITCH_GND_VIAS` / `finish stitch-vias` | 全层避障空间哈希（严避所有焊盘、走线、非 GND 铜条与既有过孔）+ `PCB_PrimitiveVia.create` | 自动沿板框周界与内部开阔 GND 铜皮铺设屏蔽与热过孔阵，**经官方原生 DRC 实测 `0` 违例，单次 `Ctrl + Z` 撤销** |
| **🎨 ⑦ 零 DRC 四色沉金二次元 / 徽章痛板**<br/>`ANIME_ART_STAMP` / `finish art` | 4×4 Bayer 半色调 + 裸焊盘/安装孔智能镂空 + GND 铜皮限定 24K 阻焊开窗 + `PCB_PrimitiveImage.create` | 内置零依赖赛博二次元萌宠徽章并支持任意外部 PNG/JPG（可选 Pillow），自动躲开所有焊盘与安装孔、仅在安全 GND 铜皮内开窗露 24K 沉金高光（支持导出哑光黑金仿真预览 PNG），**原生 DRC `0` 违例，单次 `Ctrl + Z` 撤销** |
| **🚀 ⑧ 投板前 10 秒总闸门**<br/>`PRE_TAPEOUT_GATE` | 串联 `audit` + `schdiff` + `layout-check` + `quality` + 活体 `rebuildAllCopperRegions()` + 官方 `pcb_Drc.check` | 一键跑完离线 15 关、6 维卓越度门禁与官方原生 DRC，输出 `GO` / `NO-GO` / `NO-GO_REBUILD_FROM_ZERO` 裁决，失败自动在画布画红笔靶心 |

<p align="center">
  <img src="./docs/assets/finishing_anime_enig_showcase.png" alt="零 DRC 四色沉金二次元痛板：嘉立创 v4.1 底层活体实拍与哑光黑金仿真预览" width="100%" />
</p>

<p align="center">
  <img src="./docs/assets/finishing_silk_pins_vias_showcase.png" alt="发厂前收尾三件套：极简丝印排版 V2、接插件自动功能贴标与零碰撞 GND 屏蔽过孔阵" width="100%" />
</p>

> **语音 / 自然语言直控与 `dsh` Computer Use 协同**：配套零依赖 Windows 悬浮语音驾驶舱（`tools/启动_dsh语音控嘉立创.ps1`）及 `DeepSeek Harness (dsh)` 零基础安装与开启电脑控制全攻略，详见 **[docs/DSH_COMPUTER_USE_PLAYBOOK.md](./docs/DSH_COMPUTER_USE_PLAYBOOK.md)**。

---

## 四、3 步快速上手 & AI 模型分级复用指南

> [!TIP]
> **零安装在线试用**：访问 **[五合一在线驾驶舱](https://arvinssss.github.io/jlc-eda-xray-guard-/)**，即可在浏览器本地直接体验 2D 透视、故障拦截、3D 栈层动画、门禁滑块与多物理场仿真，并支持直接拖入本地 `.epcb2` / `.epro2` 文件离线体检。

### 第 1 步：安装（仅需 Python 3.10+，核心零第三方依赖）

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
  pip install -e ".[physics]"   # 仅需 numpy + scipy；若本机安装 LTspice 自动接入瞬态仿真
  ```
- **开启跨平台 C++20 极速核（`native-audit`，未编译时纯 Python 核心全功能独立运行）**：
  ```bash
  python3 native/build.py        # Linux (.so) / macOS (.dylib)
  py -X utf8 native/build.py     # Windows (.dll)
  ```
</details>

### 第 2 步：核心命令速查

将 `<工程路径>` 替换为 `.eprj3` 工程目录、`.eprj3` 文件、`.epcb2` 或 `.epro2` 文件即可：

```bash
# 1. 15 道离线电气/几何/同构硬门禁（断铜孤岛 / 短路 / 高压净距 / 钻孔 / 90° / 盘中孔 / 6-Hop）
jlc-xray-guard audit <工程路径>

# 2. 离线原理图 ↔ PCB 逐脚网表对账（含同位号重复焊盘冲突检测）
jlc-xray-guard schdiff <工程路径>

# 3. 正向布局纯黄框门禁 & 6 维布局布线卓越度审查（结构不过关熔断 REBUILD_FROM_ZERO）
jlc-xray-guard layout-check <工程路径>
jlc-xray-guard quality <工程路径>

# 4. 自然语言活体直控 & 4 项瑞士军刀收尾工具（均支持单次 Ctrl+Z 撤销）
jlc-xray-guard do "跑一遍投板前总闸门检查" --project <工程路径>
jlc-xray-guard do "分屏对照原理图和PCB，定位到 U1" --project <工程路径>
jlc-xray-guard finish silk <工程路径> --mode dense_minimal --live   # 极简大厂级丝印排版 V2
jlc-xray-guard finish pin-labels <工程路径> --live                   # 接插件自动功能丝印贴标
jlc-xray-guard finish stitch-vias <工程路径> --pitch 4.0 --live      # 零碰撞 GND 屏蔽过孔阵
jlc-xray-guard finish art <工程路径> --side bottom --preview out/art.png --live  # 零 DRC 沉金二次元痛板

# 5. 启动双向实时联动 2D X-Ray 审板台（默认隐藏铺铜，支持保存后自动热刷新）
jlc-xray-guard studio --root <工程父目录>

# 6. 多物理场实算实验室 & 零外链交互报告 / 3D 栈层炸开导出
jlc-xray-guard sim <工程路径> -o out/sim_lab.html
jlc-xray-guard report <工程路径> -o out/report.html
jlc-xray-guard view3d <工程路径> -o out/board3d.html
jlc-xray-guard bundle <工程路径> -o out/studio.html
```

#### 统一退出码契约（适用于本地开发、CI/CD 与任意 AI Agent）

| 退出码 | 语义 | 工程动作 |
| :---: | :--- | :--- |
| 🟢 **`0`** | **`PASS`** | 无 `ERROR` 级硬伤，可进入下一阶段或发厂。 |
| 🔴 **`2`** | **`FAIL`** | 检出明确缺陷，按输出的 `rule_id`、毫米坐标 `[x, y]` 或 `push` 向量定点修复。 |
| 🟡 **`4`** | **`UNKNOWN / NOT_BUILT`** | 可选组件（`lceda-pro` / C++20 / `numpy`）未就绪，绝不伪装通过，如实提示。 |

### 第 3 步：零接口直给提示词 & AI 模型能力分级指南

本项目不绑定任何特定模型或重型插件协议。根目录内置跨模型规范 **[AGENTS.md](./AGENTS.md)** 与 **[skill/SKILL.md](./skill/SKILL.md)**，主流 AI 编程工具（Claude Code / Cursor / Codex / DeepSeek `dsh` / Qwen / Trae / OpenCode / Antigravity）均可通过自然语言提示词直接驱动。不同硬件研发环节建议按需选用对应算力档位的模型：

| 能力层级 | 推荐模型定位 | 典型适用场景 | 对应本工具能力 |
| :---: | :--- | :--- | :--- |
| **L0 · 无 LLM 依赖** | 纯确定性算法引擎（0 Token） | 毫秒级物理断铜/净距/DFM/6-Hop 硬门禁、原理图逐脚对账、黄框避让、多物理场 PDE 求解、2D/3D 离线可视化 | `audit` · `schdiff` · `iso` · `layout-check` · `sim` · `native-audit` · `report` · `view3d` · `bundle` |
| **L1 · 通用性价比模型** | 常规编程 / 快速工具调用模型（如 Flash / Mini / 常规代码模型） | 标准化体检汇报、按 `lint` 护栏编写 `eda.*` 脚本、批量丝印/标错/分屏指令路由、CI 回归与生产出包核验 | `do` · `lint` · `invoke` · `lcsc` · `pack` · `drc` · `dsh` 快捷指令 |
| **L2 · 顶级推理模型** | 强推理 / 多模态视觉审稿模型 | 原理图完成后 `P0/P1/P2` 电气优先级划分、芯片手册 Layout 约束提炼、关键分区（Type-C / 开关热回路 / 晶振 / 主控扇出）微距截图深度审稿与疑难排障 | 结合 `AGENTS.md` + `docs/PROMPTS.md` + 审板台分区高清特写联合审稿 |

#### 一键复制给任意 AI Agent 的标准体检提示词

```text
请先阅读仓库根目录的 AGENTS.md，然后对嘉立创工程 <工程路径> 执行一次只读打板前全面体检：
1. 运行 `jlc-xray-guard audit <路径> --json`（15 道门禁，严禁擅自加 --allow-diff）与 `layout-check <路径> --json`；
2. 若存在原理图，运行 `jlc-xray-guard schdiff <路径> --json` 逐脚对账；
3. 导出 `out/report.html`、`out/board3d.html`、`out/studio.html`（若已安装 physics 环境追加 `sim` 导出 `out/sim_lab.html`）；
4. 按「致命 ERROR（附 rule_id、毫米坐标与修复建议）→ WARN 警告 → 过关总结 → 报告路径」结构化汇报。
```

> 更多开箱即用的多场景提示词模板见 **[docs/PROMPTS.md](./docs/PROMPTS.md)**。

---

## 五、核心架构、多引擎交叉验证与 21 条完整命令

所有子系统采用**高内聚、低耦合独立子包**设计（由 `test_module_decoupling_boundaries` 单测自动守护边界），既可协同闭环，也可按需裁剪复用。关于离线引擎与嘉立创官方原生 DRC 如何形成三层纵深防御（以及可选外部跨工具复核思路），详见 **[多引擎交叉验证架构解析](./docs/MULTI_ENGINE_CASE_STUDY.md)**。

<p align="center">
  <img src="./docs/assets/chain_isomorphism_flow.png" alt="6-Hop 同类链路穿透比对与交互式 X-Ray 审板台核心能力" width="100%" />
</p>

<p align="center">
  <img src="./docs/assets/audit_gate_dashboard.png" alt="离线硬门禁全景矩阵与毫秒级耗时拆解" width="100%" />
</p>

```mermaid
flowchart TB
    IN["任意 EasyEDA Pro 工程<br/>.eprj3 / .epcb2 / .esch2 / .epro2"]

    subgraph CORE["① 核心离线解析与审计层（纯 Python 标准库 · 0 依赖）"]
      P1["epcb_parser / esch_parser<br/>V3 日志重放 · 底层镜像校准 · 热焊盘辐条还原"]
      R1["rules_gate + isomorphism<br/>15 道离线电气/几何硬门禁 · G45 6-Hop 同构"]
      SD["sch_diff<br/>SCH ↔ PCB 逐脚双向对账与冲突焊盘校验"]
    end

    subgraph DECOUPLED["② 五大独立解耦专业引擎（互不耦合 · 按需启用）"]
      CY["courtyard.py<br/>L1/L2 纯黄框门禁 + 正交 push 向量"]
      PH["physics/ (可选 numpy/scipy)<br/>Laplace 压降 · 2.5D 热 · FDTD 电磁 · LTspice"]
      NT["native/ (可选跨平台 C++20)<br/>3.5ms 连续间距 · 8.7ms 铜颈 · 68.5M/s 布局"]
      EX["eda_exec/ + lceda_bridge<br/>5ms API 防幻觉 lint · invoke · lcsc · pack · drc"]
      LV["live_commander + finishing + studio_server<br/>嘉立创 v4.1 活体同步 · 丝印/贴标/地孔/沉金痛板"]
    end

    subgraph OUT["③ 零外链交互可视化 & 全模型统一出口"]
      VIS["report / view3d / bundle / studio / sim_lab<br/>单文件离线 HTML · GitHub Pages 五合一驾驶舱"]
      CLI["Unified CLI (21 命令) · Python SDK · 语音驾驶舱<br/>AGENTS.md · 任意 AI Agent / dsh 零配置直驱"]
    end

    IN --> P1 & CY & PH & EX & LV
    P1 --> R1 & SD & NT & VIS
    R1 & SD & CY & PH & NT & EX & LV --> CLI
    PH --> VIS
```

| 能力维度 | 传统单引擎 DRC | 人工逐层核查 | **JLC EDA X-Ray Guard** |
| :--- | :---: | :---: | :--- |
| **物理断铜孤岛 + 热焊盘辐条还原** | ✅ 需启动 GUI | ⚠️ 密板难辨 | ✅ **离线纯 Python 并查集还原 315 辐条，`< 500 ms` 零误报** |
| **多通道 6-Hop 同构（拦截 0-DRC 错连）** | ❌ 查不出 | ⚠️ 极易漏看 | ✅ **16 ms 穿透 6 跳无源件，毫秒锁死错连坐标** |
| **原理图 ↔ PCB 逐脚对账 (`schdiff`)** | ⚠️ 依赖网表同步 | ⚠️ 百脚低效 | ✅ **直读 `.esch2`，841 脚 0 误报，约 `0.45 s`** |
| **正向布局纯黄框门禁 (`layout-check`)** | ⚠️ 仅基础碰撞 | ❌ 靠目测估距 | ✅ **离线查 `layer48`+`layer3` 并输出正交 `push` 向量** |
| **嘉立创 v4.1 活体自动化 & 双向联动** | ❌ 需手动逐项操作 | ❌ 重复繁琐 | ✅ **画布红笔标错 · 分屏定位 · 单层 X光 · 丝印理顺 · 10 秒总闸门** |
| **多物理场数值仿真 (`sim`)** | ❌ CLI 不支持 | ❌ 依赖商业套件 | ✅ **2.5D 热 + FDTD 电磁 + Laplace 压降 + LTspice 零外链实验室** |
| **15 道离线门禁 + 9 项板厂阈值覆盖** | ⚠️ 缺 R1/G43/高压分层 | ❌ 难量化 | ✅ **15 关硬规则 + 9 个 CLI 覆盖参数 + 交互滑块** |
| **防幻觉静态 `lint` & 隔离出包 (`eda_exec`)** | ❌ 运行后才报错 | ❌ 手动导出核验 | ✅ **5 ms 静态验 `eda.*` API + 隔离导出 Gerber/BOM/CPL 验哈希** |

<details>
<summary>📋 <b>点此展开：全部 21 条 CLI 命令速查表</b></summary>

| 命令 | 所属解耦模块 | 一句话用途 |
| :--- | :---: | :--- |
| `audit <path>` | `rules_gate` | 15 道离线物理连通 + 净距 + DFM + 6-Hop 同构审计（支持 9 项阈值覆盖） |
| `schdiff <eprj3>` | `sch_diff` | 离线原理图 `.esch2` ↔ PCB 逐脚网表双向对账与冲突焊盘检测 |
| `iso <path>` | `isomorphism` | 单独运行 G45 6-Hop 多通道复用电路同构证明 |
| `layout-check <path>` | `courtyard` | 离线 L1 塑封体 + L2 纯黄框正向布局门禁，输出正交 `push` 避让向量 |
| `quality <path>` | `quality` | 6 维布局布线卓越度审查（绕行/过孔/参考面/跨距/卫生/拥挤），不过关熔断 `REBUILD_FROM_ZERO` |
| `finish <subtool> <path>` | `finishing` | 4 项投板前瑞士军刀：`silk`（丝印 V2）/ `pin-labels`（排针贴标）/ `stitch-vias`（地孔阵）/ `art`（零 DRC 沉金二次元痛板），加 `--live` 原子注入嘉立创 |
| `do "<instruction>"` | `live_commander` | 自然语言/语音路由直控嘉立创 EDA（标错/分屏/X光/丝印/贴标/地孔/痛板/总闸门/3D/铺铜） |
| `studio` | `studio_server` | 启动本地双向实时联动 2D X-Ray 审板台 HTTP 服务（支持局域网平板） |
| `sim <path> -o lab.html` | `physics` *(可选)* | 4 求解器多物理场数值仿真（Laplace / 2.5D 热 / FDTD 电磁 / LTspice） |
| `report <path> -o <html>` | `report_builder` | 导出零外链交互体检报告（门禁面板 + 板厂阈值滑块 + SCH 对账） |
| `view3d <path> -o <html>` | `view3d_builder` | 导出零外链 3D 悬空栈层炸开 + 网络脉冲高亮网页 |
| `bundle <path> -o <html>` | `bundler` | 导出零依赖 2D X-Ray 审板台（`--blank` 导出通用空白拖放版） |
| `native-audit <path>` | `native/` *(可选)* | 3.5 ms 跨平台 C++20 连续间距 + 形态学铜颈审计 |
| `lint <js_path>` | `eda_exec` | 5 ms 离线静态校验 JS 脚本中的 `eda.*` API 方法名（防模型幻觉） |
| `invoke <script.js>` | `eda_exec` | 自动先跑 `lint`，再经官方 `lceda-pro` 隔离执行脚本（默认只读副本） |
| `lcsc <query>` | `eda_exec` | 在线查询立创商城 C 编号/关键字的真实符号、封装、引脚与 3D 模型 |
| `pack <eprj3> -o <dir>` | `eda_exec` | 从隔离副本导出 Gerber / BOM / CPL 生产包并核验魔数与 SHA-256 |
| `drc <eprj3>` | `lceda_bridge` | 在临时隔离副本上调用官方 `lceda-pro --headless` 原生 DRC |
| `extract <path>` | `epcb_parser` | 导出底层精确解析几何、底层镜像校准焊盘、热焊盘辐条与网表 JSON |
| `doctor` | `lceda_bridge` + `native` | 一次性检查官方 `lceda-pro` CLI 与 C++20 原生加速核就绪状态 |
| `plan` *(垂直插件示例)* | `fc_planner` | 可扩展器件红黑榜选料顾问 + MCU 零冲突引脚规划示例 |
</details>

<details>
<summary>🛡️ <b>点此展开：15 道离线硬门禁明细 & 跨平台 C++20 加速核（7,207 行）</b></summary>

| # | 规则 ID | 分类 | 级别 | 判据与默认门槛（JLC 6L 1oz 基线） | CLI 覆盖参数 |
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
| 10 | `TOPO-UNCONNECTED-NET` | 电气 | `ERROR` | 物理铜连通图（含走线/过孔/灌注铺铜/热焊盘辐条）断铜孤岛阻断 | — |
| 11 | `TOPO-UNPOURED-OUTLINE` | 电气 | `WARN` | 存在未灌注铜皮的空铺铜框告警 | — |
| 12 | `GEOM-CLEARANCE-SHORT` | 电气 | `ERROR` | 异网铜皮直接电气短路（净距 `< 0.015 mm`） | — |
| 13 | `GEOM-CLEARANCE` | 电气 | `ERROR` | 异网信号净距 `< 0.125 mm` / 高压与功率轨 `< 0.195 mm` | `--min-clearance` / `--power-clearance` |
| 14 | `GEOM-DRILL-COLLISION` | DFM | `ERROR` | 异网过孔与通孔焊盘钻孔壁距 `< 0.300 mm` 干涉阻断 | `--via-wall` |
| 15 | `ISO-6HOP` | 拓扑 | `ERROR` | G45 6-Hop 多通道复用电路同构证明（`FATAL GED > 0` 阻断） | `--allow-diff` / `--depth` |

**可选跨平台 C++20 加速核（标准 `std::thread`，Windows `.dll` / Linux `.so` / macOS `.dylib`，无 AVX-512 自动标量回退）**：
- **[`native/pcb_turbo.cpp`](./native/pcb_turbo.cpp)**（5,040 行）：6 层 255 件全板连续间距审计 **`3.5 ms`** + 4 平面 `0.10 mm` 形态学铜颈预审 **`8.7 ms`** + 八方向连续推挤松弛。
- **[`native/pcb_placer_turbo.cpp`](./native/pcb_placer_turbo.cpp)**（2,167 行）：16 路 AVX-512 功率障壁向量化，50,000 次冲突扫描 **`0.73 ms`（6,850 万次/秒）**。详见 [native/README.md](./native/README.md)。
</details>

<details>
<summary>🧪 <b>点此展开：仓库内置 4 套公开脱敏基准板复现命令 & Python SDK 示例</b></summary>

1. **电源模块正例**：`jlc-xray-guard audit examples/buck_40v3a_module` + `schdiff` + `layout-check` + `sim -o out/sim.html` → 全部 `PASS`（exit `0`），`audit ~14 ms`，40/40 脚对齐，热/电磁/压降/LTspice 四求解器实测通过。
2. **6 层 255 件高密板正例**：`jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9` + `schdiff` + `native-audit` → 15 关全绿、`411/412` 严格同构、841 脚 0 差异、315 根热焊盘辐条完整还原、C++20 连续间距 `0` 违例（`3.5 ms`）。
3. **0-DRC 故障实战负例**：`jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` + `schdiff` → 精准捕获 `GEOM-ORTHO-90 @ [25.4, 63.5]`、`ISO-6HOP @ [62.94, 72.82]` 与 `SCH-PIN-NET-MISMATCH R_GH2U.2`（exit `2`）。
4. **旧工艺召回负例**：`jlc-xray-guard audit examples/esc_single_40x40` → 稳定召回多类旧工艺窄线、非八方向、盘中孔、悬空、直角与锐角缺陷（exit `2`）。

```python
from jlc_xray_guard import build_audit_report_html, build_view3d_html, run_board_audit
from jlc_xray_guard.courtyard import run_layout_check
from jlc_xray_guard.physics import run_multiphysics_sim

audit = run_board_audit("examples/buck_40v3a_module")
layout = run_layout_check("examples/buck_40v3a_module")
sim = run_multiphysics_sim("examples/buck_40v3a_module", output_html="out/sim_lab.html")
```

深度文档索引：[AGENTS.md](./AGENTS.md) ｜ [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) ｜ [docs/USAGE.md](./docs/USAGE.md) ｜ [docs/PROMPTS.md](./docs/PROMPTS.md) ｜ [docs/DSH_COMPUTER_USE_PLAYBOOK.md](./docs/DSH_COMPUTER_USE_PLAYBOOK.md) ｜ [docs/MULTI_ENGINE_CASE_STUDY.md](./docs/MULTI_ENGINE_CASE_STUDY.md) ｜ [docs/MODEL_BENCHMARK.md](./docs/MODEL_BENCHMARK.md) ｜ [native/README.md](./native/README.md)
</details>

---

## 六、实测验收对照表与开源协议

| 编号 | 核心验收项 | 一键验证命令 | 实测结果 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| T1 | 无损解析 `.eprj3`/`.epcb2`、底层全角 MirrorY、槽孔与热焊盘辐条 | `jlc-xray-guard extract examples/esc_4in1_6layer_65x65` | 255 件 / 860 焊盘 / 6 层 / 315 辐条，底层 `0°/90°/180°/270°` 与 `slots` 精确对齐 | ✅ |
| T2 | 15 道离线硬门禁（断铜 / 短路 / 高压净距 / 钻孔 / 6-Hop） | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9` | 黄金板 `0E/0W`（`< 500 ms`）；故障板精准拦截直角 + 6-Hop（exit `2`） | ✅ |
| T3 | 原理图 `.esch2` 只读解析 + SCH↔PCB 逐脚对账与冲突焊盘检测 | `jlc-xray-guard schdiff examples/fault_injection_demo --json` | 黄金板 841 脚 0 误报；故障板命中 `R_GH2U.2`，`< 800 ms` | ✅ |
| T4 | 正向布局纯黄框门禁 + 正交 `push` 向量（含高密板加速） | `jlc-xray-guard layout-check examples/buck_40v3a_module --json` | `buck` 16 件 `PASS`；255 件高密板 `< 0.5 s`；碰撞样板精确吐出 `push` 向量 | ✅ |
| T5 | 4 求解器多物理场仿真 + 零外链网页实验室 | `jlc-xray-guard sim examples/buck_40v3a_module -o out/sim.html` | 热/电磁/压降/LTspice 全通，能量误差 `0.0%`，外部 CDN 为 `0` | ✅ |
| T6 | 嘉立创 v4.1 活体双向同步 + 5 项官方 API 自动化 + 安全红线 | `jlc-xray-guard do "看看 3D 视图" --project examples/buck_40v3a_module --dry-run` | 标错/分屏/X光/丝印/总闸门全通；自动布线指令稳定拦截（exit `2` / HTTP `403`） | ✅ |
| T7 | 零外链可视化导出 + C++20 加速核 + 6 维卓越度审查 + 57 项单测 | `python -m unittest discover -s tests -v` | **57/57 全绿**（涵盖 15 关门禁、6 维卓越度一致性、无 `scipy` 优雅降级、双向同步与 5 项活体引擎） | ✅ |

- **开源协议**：[MIT License](./LICENSE)
- **工程免责声明**：本工具提供的离线门禁、同构证明、布局校验、多物理场数值仿真、虚拟万用表及活体自动化均为辅助工程审计手段；**生产发厂前仍须以嘉立创 EDA 官方原生 DRC 与打样实测结果为准**。
