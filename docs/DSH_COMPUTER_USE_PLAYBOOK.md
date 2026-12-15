# 语音 / 自然语言直控 × `dsh` Computer Use 协同操控嘉立创 EDA 指南

> **适用环境**：Windows 10/11 (x64) / macOS 13+ · 嘉立创 EDA 专业版 `v4.1.70+`（实测 `v4.1.128`）· `jlc-eda-xray-guard` · 可选 `DeepSeek Harness (dsh)`
>
> **设计定位**：采用 **「官方精确 API 活体直控 + 离线 0.001 mm 门禁底座 + 可选 `dsh` Computer Use 桌面视觉协同」** 双通道架构。无需编写死板插件接口，通过自然语言提示词或语音指令，即可安全完成嘉立创 EDA 专业版的自动审核、画布标错、分屏交叉定位、单层 X-Ray 透视、丝印整理、重铺铜与官方 DRC 复核。

---

## 一、零基础安装 `dsh` 与开启电脑控制（Computer Use）

如果希望在纯 CLI 与官方活体 API 之外，进一步赋予大模型直接观察桌面窗口、操作 GUI 菜单与截图终审的能力，可按以下 4 步完成 `DeepSeek Harness (dsh)` 安装与电脑控制（Computer Use）配置：

### 步骤 1：安装 DeepSeek Harness 桌面端与 `dsh` 命令
1. 前往 DeepSeek 官方渠道下载并安装对应平台的 **DeepSeek Harness** 桌面应用（支持 Windows 64 位与 macOS Apple Silicon 13+）。
   - *开发者替代方式*：如已安装 Node.js，也可直接运行 `npx @deepseek-ai/dsh web` 启动本地 Web 服务。
2. 在桌面端顶部菜单注册命令行工具：
   - **Windows**：打开应用菜单 → 选择 **`Manage dsh Command…`** → 点击 **`Install`**；
   - **macOS**：打开菜单栏 DeepSeek Harness → 选择 **`Manage dsh Command…`** → 点击 **`Install`** 并通过系统管理员授权。
3. 新开终端验证安装结果：
   ```bash
   dsh --version
   ```

### 步骤 2：开启内置 `Computer Use` 插件（默认关闭）
1. 打开 DeepSeek Harness 桌面端或本地 Web UI；
2. 进入左侧或设置页的 **`Plugins`（插件管理）**；
3. 找到内置的 **`Computer Use`** 插件（位于内置/实验性插件区），将开关切换为 **`On`（开启）**。

### 步骤 3：授予系统级窗口与屏幕权限
- **Windows**：`dsh` 通过原生 .NET UI Automation 助手识别并操控指定窗口。如系统弹出用户账户控制（UAC）或首次应用权限确认提示，点击允许即可。
- **macOS**：进入 **`系统设置 → 隐私与安全性`**，为内置助手 **`DSH Computer Use.app`** 分别勾选 **`辅助功能（Accessibility）`** 与 **`屏幕录制（Screen Recording）`** 权限。

### 步骤 4：配置模型与单应用授权
1. 在 `dsh` 会话中选择支持桌面控制与并行工具调用的模型配置（如 `DeepSeek-V4.1-Flash` / `deepseek-flash`）；
2. 首次要求操作嘉立创 EDA 专业版时，`dsh` 会弹出**单应用访问授权（Per-App Consent）**提示——仅放行嘉立创 EDA 窗口，兼顾自动化效率与桌面隐私安全。

<details>
<summary>💡 <b>进阶：在其他 MCP 客户端（Claude Code / Cursor 等）中复用 `dsh` 的桌面控制能力</b></summary>

`dsh` 支持以标准 `stdio` 协议导出独立 `cua-mcp` 服务，无需切换主编辑器即可跨客户端复用其桌面控制能力：
```bash
mkdir -p "${DSH_HOME:-$HOME/.dsh}/profiles/cua-mcp"
printf '%s\n' '{ "name": "dsh-profile-cua-mcp", "private": true, "dependencies": {}, "dsh": { "profile": { "bundles": ["@deepseek-ai/dsh-cua-mcp"] } } }' > "${DSH_HOME:-$HOME/.dsh}/profiles/cua-mcp/package.json"
npx @deepseek-ai/dsh --profile cua-mcp
```
</details>

---

## 二、双通道混合架构：为什么比纯视觉鼠标点击更稳定？

纯桌面视觉模型直接拖拽 `0.4 mm` 细间距焊盘容易出现像素漂移。本工具将**高精度数值几何与原生 EDA API** 交给通道 A，将**视觉巡检与复杂界面交互**交给通道 B：

```mermaid
flowchart TB
    V["🎤 语音 / 自然语言指令<br/>(jlc-xray-guard do · Win+H 听写 · 离线 SAPI · 文本提示词)"] --> R["🧠 意图路由 & 双通道协调<br/>(live_commander · 任意 AI Agent / dsh)"]

    R -->|"通道 A：0.001 mm 精准底座 + 官方活体 API"| CLI["⚡ jlc-eda-xray-guard CLI & Live API<br/>• 15 关离线审计(<0.5s) / schdiff / layout-check<br/>• 画布红笔靶心标错 / 原理图⇄PCB 自动分屏<br/>• 6 层单层灰阶 X-Ray / 全板丝印智能理顺<br/>• 10 秒投板前总闸门 (重铺铜 + 官方 DRC)"]

    R -->|"通道 B：桌面视觉眼 + 确定性 GUI 操作"| GUI["🖥️ dsh Computer Use 桌面协同<br/>• Ctrl+F 按位号精准居中跳转（零像素盲点）<br/>• 属性面板精确键入 X/Y/旋转角（零鼠标抖动）<br/>• 2D 微距分区放大 + 3D 多角度巡检截图"]

    CLI <-->|"精确坐标 / push 向量 / 诊断闭环"| GUI
    GUI -->|"修改后自动回验"| GATE["✅ 离线 15 关 + 嘉立创官方 DRC 全绿 → 人工目检签核"]
```

### 职责分工原则

| 研发环节 | 通道 A · 离线数值底座与官方活体 API | 通道 B · `dsh` Computer Use 视觉协同 |
| :--- | :--- | :--- |
| **全板体检与断铜/错连定位** | `audit --json`、`schdiff --json`、`ANNOTATE_ERRORS` 画布红笔标错 | 针对标红靶心区域放大复核局部铜皮与器件周边环境 |
| **原理图与 PCB 联合排错** | `SPLIT_SCH_PCB` 一键左右分屏并交叉点亮目标位号/网络 | 同步阅读两侧视图、核查设计意图并截图归档 |
| **撞件排查与精准挪件** | `layout-check --json` 计算精确碰撞对与正交 `push` 毫米向量 | `Ctrl+F` 选中后在**右侧属性面板精确键入毫米坐标**（禁用鼠标盲拖） |
| **丝印整理与单层透视** | `TIDY_SILKSCREEN` 原子命令组理顺丝印（支持 1 次 `Ctrl+Z`）；`XRAY_LAYER` 单层灰阶透视 | 快速目检丝印可读性与高速/电源内电层完整度 |
| **铺铜、官方 DRC 与 3D 巡检** | `PRE_TAPEOUT_GATE` 串联离线全检 + 重建铺铜 + 官方 `pcb_Drc.check` | 切换 2D 分区放大与 3D 预览多角度旋转，交付人工签核 |

---

## 三、开箱即用：自然语言直控与 5 项官方活体自动化

无需额外配置，直接通过命令行 `jlc-xray-guard do` 或 Windows 悬浮语音驾驶舱即可自动匹配本地嘉立创工程、拉起/复用活体窗口并执行复合动作：

```bash
# 1. 画布红笔标错 / 一键清标（官方 IndicatorMarkers，不脏工程文件）
jlc-xray-guard do "把画布标红所有错件" --project <你的工程路径>
jlc-xray-guard do "清除红圈标记" --project <你的工程路径>

# 2. 原理图 ⇄ PCB 左右自动分屏 + 交叉高亮定位 / 一键合并
jlc-xray-guard do "分屏对照原理图和PCB，定位到 U1" --project <你的工程路径>
jlc-xray-guard do "合并分屏" --project <你的工程路径>

# 3. 多层板单层灰阶 X-Ray 透视（非激活层自动变灰半透明）/ 恢复全景
jlc-xray-guard do "X光单层聚焦顶层" --project <你的工程路径>
jlc-xray-guard do "退出单层聚焦" --project <你的工程路径>

# 4. 全板可见丝印防碰撞智能理顺（单次 Ctrl+Z 完整撤销）
jlc-xray-guard do "一键整理丝印" --project <你的工程路径>

# 5. 投板前 10 秒总闸门（离线 15 关 + 卓越度评分 + 重建铺铜 + 官方 DRC → GO / NO-GO / REBUILD_FROM_ZERO）
jlc-xray-guard do "跑一遍投板前总闸门检查" --project <你的工程路径>

# 6. 布局布线卓越度审查（6 大维度打分，结构不及格直接熔断 REBUILD_FROM_ZERO，禁止局部修补）
jlc-xray-guard quality <你的工程路径>
jlc-xray-guard do "体检布局布线质量" --project <你的工程路径>

# 7. 常规视图与默认无损隐藏铺铜巡检
jlc-xray-guard do "隐藏铺铜看看顶层并定位到 Type-C" --project <你的工程路径>
jlc-xray-guard do "恢复铺铜看看 3D 视图" --project <你的工程路径>
```

---

## 四、嘉立创 EDA 专业版「零像素抖动」GUI 操作速查

当通过 `dsh` Computer Use 操控桌面界面时，优先使用确定性快捷键与属性数值框，彻底规避鼠标点击偏差：

1. **精准跳转任意位号**：先由 CLI 获取目标位号 → 在 PCB 窗口按 **`Ctrl + F`** → 输入位号回车 → 画布自动居中高亮。
2. **毫米级挪件与旋转**：选中器件后直接在右侧属性面板点击 **`X` / `Y` / `旋转角度`** 输入精确毫米值回车（完整保留原生 `Ctrl + Z` 撤销栈）。
3. **高频核心快捷键**：
   - **`Shift + B`**：重建全部铺铜；
   - **`Ctrl + S`**：保存当前文档（触发审板台 1.6s 自动热刷新）；
   - **`Ctrl + Z`**：单步撤销；
   - **`Space`**：逆时针旋转 `90°`；
   - **官方原生 DRC**：顶部菜单 `设计 (Design) → 检查 DRC (Check DRC)`；
   - **3D 实景巡检**：顶部菜单 `视图 (View) → 3D 预览 (3D Preview)`。

---

## 五、六条桌面自动化安全红线

1. **严禁调用自动布局 / 自动布线**：禁止点击嘉立创内置「自动布局 / 自动布线」或任何一键端到端黑盒生成入口（`live_commander` 与 `studio_server` 内置硬拦截）。
2. **严禁在烂布局/烂布线上局部打补丁（不过优秀关一律重头来）**：若 `jlc-xray-guard quality` 返回 `REBUILD_FROM_ZERO`（`allow_local_patch = False`，例如高速信号大绕行、过孔泛滥、内层参考面切碎、差分/ESD/晶振跨距失控或系统性走线混乱），**严禁在现有烂底子上局部挪件修线**；必须保留已冻结的原理图，清空 PCB 布局/布线从头重新规划与布线。
3. **先只读审计，后动桌面界面**：每次进入改板流程前，先运行离线只读命令获取确凿坐标与诊断结论。
4. **修改前留退路**：动盘前确保工程已保存或使用隔离副本；批量修改全部包裹在原子命令组中，支持单次 `Ctrl + Z` 回滚。
5. **细间距器件禁止鼠标盲拖**：`0.4 / 0.5 mm` QFN 与精密器件一律通过属性面板键入精确毫米坐标或经 `lint` 校验通过的脚本调整。
6. **改后必复验 + 人工放大签核**：修改并重铺铜后必须复跑离线门禁、`quality` 卓越度门禁与官方原生 DRC，并对关键分区放大截图由人工最终确认。

---

## 六、开箱即用的 `dsh` 自然语言提示词模板

### 场景 A · 只读体检 + 画布红笔标错 + 局部巡检（零改板）
```text
请阅读 AGENTS.md 和 docs/DSH_COMPUTER_USE_PLAYBOOK.md，用双通道模式对嘉立创工程 `<你的工程路径>` 做只读全面体检（禁止修改文件）：
1. 通道 A 并行运行 `jlc-xray-guard audit --json`、`schdiff --json`、`layout-check --json`（如已编译 C++20 内核追加 `native-audit --json`）；
2. 运行 `jlc-xray-guard do "画布标红所有错件" --project <你的工程路径>` 将问题位置标在嘉立创画布上；
3. 通道 B 切到嘉立创 EDA 窗口，对排名前 3 的问题位号按 Ctrl+F 居中放大核查并截图，按「致命 ERROR（含毫米坐标与改法）→ WARN 告警」汇总汇报。
```

### 场景 B · 精准修撞件 + 重铺铜 + 官方 DRC 复核
```text
请遵循 docs/DSH_COMPUTER_USE_PLAYBOOK.md 的安全红线（禁用自动布线、禁用鼠标盲拖）处理 `<你的工程路径>` 的布局碰撞：
1. 先跑 `jlc-xray-guard layout-check <路径> --json` 拿到精确碰撞对与正交 push 避让向量；
2. 仅针对不破坏 P0 关键热回路的 P1/P2 器件，在嘉立创中 Ctrl+F 定位并在右侧属性面板键入精确新坐标；
3. 按 Shift+B 重建铺铜、Ctrl+S 保存，最后执行 `jlc-xray-guard do "跑一遍投板前总闸门检查" --project <路径>` 确认碰撞与 DRC 全部归零后截图汇报。
```

### 场景 C · 发厂前精修（丝印 V2 / 排针贴标 / 地孔阵 / 沉金痛板）+ 终极总闸门 + 生产出包
```text
请按 AGENTS.md 执行发厂前精修与最终验收：
1. 按需运行 `jlc-xray-guard finish silk --mode dense_minimal --live`、`finish pin-labels --live`、`finish stitch-vias --live` 与 `finish art --side bottom --live`（均支持单次 Ctrl+Z 完整撤销）；
2. 运行 `jlc-xray-guard do "跑一遍投板前总闸门检查" --project <你的工程路径>` 并核验 `audit`、`schdiff`、`layout-check`、`quality` 与官方原生 DRC 全绿；
3. 切到嘉立创 EDA 执行顶/底层与 3D 预览多角度视觉核查；
4. 确认无误后运行 `jlc-xray-guard pack <你的工程路径> -o out/fab --json` 导出 Gerber / BOM / CPL 并核验 SHA-256 哈希。
```

---

## 七、配套零依赖 Windows 悬浮语音驾驶舱

仓库 `tools/` 内置零第三方依赖语音与文字直控驾驶舱，支持 **Windows 11 `Win + H` 神经网络语音听写**、**100% 离线中文 SAPI 语音识别**以及 **8 个一键快捷直控按钮**（隐藏铺铜 / 标红错件 / 分屏对照 / X光单层 / 整理丝印 / 投板总闸 / 3D 视图 / 双向审板台）：

```powershell
# 启动置顶悬浮语音驾驶舱：
pwsh -NoProfile -ExecutionPolicy Bypass -File tools/启动_dsh语音控嘉立创.ps1

# 命令行将口语直接编译为带安全红线的 dsh 双通道指令包：
py -X utf8 tools/dsh_voice_bridge.py --project <你的工程路径> --mode audit --text "检查板子有没有断线、撞件和错网，并把问题点标在嘉立创里"
```
