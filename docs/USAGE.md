# 工程使用手册（USAGE）

本文档面向硬件研发工程师、DFM 审核人员及自动化脚本/CI 维护者，详细介绍 `jlc-eda-xray-guard` 的安装部署、命令行规范、交互式审板台操作流程、官方无头 CLI 桥接及工程脱敏方法。

---

## 1. 安装与运行环境

### 1.1 系统兼容性
- **操作系统**：Windows 10/11、macOS、Linux（离线解析、审计与 Web 审板台全平台通用，无插件/协议配置门槛）。
- **Python 版本**：`Python >= 3.10`，**零第三方依赖**。
- **官方客户端（可选）**：仅 `drc` 子命令需要本地安装嘉立创 EDA 专业版桌面端 `v4.1.70+`（实测版本 `v4.1.128`）。

### 1.2 安装为本地命令（推荐）
```bash
pip install -e .
jlc-xray-guard --version
```

如在受限环境不想执行 `pip install`，可直接通过 `PYTHONPATH` 调用模块：
```bash
# Windows PowerShell
$env:PYTHONPATH = "$PWD\src"
py -X utf8 -m jlc_xray_guard --version

# Linux / macOS
PYTHONPATH=src python3 -m jlc_xray_guard --version
```

---

## 2. 输入路径自动解析规则

所有接受 `<project>` 参数的命令（`audit` / `iso` / `extract` / `bundle`）均支持 4 种输入形式，无需手动寻找内部文件路径：

1. **`.eprj3` 工程目录**：如 `examples/esc_4in1_6layer_65x65`（自动定位 `pcb/*.epcb2` 并以工程名作为标题）；
2. **`.eprj3` 工程文件**：如 `examples/buck_40v3a_module/buck_40v3a_module.eprj3`；
3. **`.epcb2` 单文件**：如 `examples/esc_single_40x40/pcb/PCB1.epcb2`；
4. **`.epro2` 归档包**：直接从 ZIP 归档读取内部 `.epcb2`（只读不解压到磁盘）。

---

## 3. 命令行与 CI/CD 退出码契约

| 退出码 | 语义 | 触发场景 |
| :---: | :--- | :--- |
| `0` | **PASS** | 命令正常完成，且 `ERROR` 级别诊断数量为 `0` |
| `2` | **FAIL** | 检出至少 1 项 `ERROR`（如 `GEOM-ORTHO-90`、`ISO-6HOP` 或原生 DRC 不通过） |
| `4` | **UNKNOWN** | 官方 `lceda-pro` 客户端未安装、无头会话启动失败或超时（**绝不将未知状态误判为通过**） |

### 3.1 诊断 JSON 规范（`schema_version: "1.0"`）
运行 `jlc-xray-guard audit <project> --json` 时输出稳定结构，可直接接入 GitHub Actions、内部质检脚本或 AI Agent：

```json
{
  "schema_version": "1.0",
  "pass": false,
  "board": {
    "title": "fault_injection_demo",
    "width_mm": 65.0,
    "height_mm": 65.0,
    "layers": 6,
    "stats": { "components": 255, "pads": 860, "nets": 161, "lines": 2350, "vias": 1026 }
  },
  "summary": {
    "errors": 27,
    "warnings": 0,
    "ortho_90_errors": 1,
    "iso_fatal_errors": 26,
    "iso_groups": 14,
    "iso_pins_audited": 412,
    "iso_pins_identical": 385,
    "iso_pins_waived": 1
  },
  "diagnostics": [
    {
      "rule_id": "GEOM-ORTHO-90",
      "severity": "ERROR",
      "layer": "L1_Top",
      "net": "M2_GH_U",
      "refs": [],
      "xy_mm": [25.4, 63.5],
      "angle_deg": 90.0,
      "reason": "Free-standing 90.0° orthogonal trace bend on L1_Top (net M2_GH_U).",
      "suggested_fix": "Replace the 90° vertex with a 45° chamfer (miter >= 0.35 mm)..."
    }
  ]
}
```

### 3.2 多路复用同构豁免语法（`--allow-diff`）
当多通道板卡存在**有意设计的单路共享外设**（例如仅 CH1 MCU 的 `Pin 9 / PA3` 接入整板温度 NTC，CH2–CH4 悬空）时，可使用 `--allow-diff` 精确豁免该引脚，而其余数百个引脚仍保持零容忍严格同构校验：

```bash
# 按引脚号或引脚功能名豁免（支持重复传入多个）
jlc-xray-guard iso examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9
jlc-xray-guard iso examples/esc_4in1_6layer_65x65 --allow-diff U_M*.PA3 --depth 6 --json
```

---

## 4. 交互式 PCB X-Ray 审板透视台（Web Studio）

### 4.1 启动本地或局域网服务
```bash
# 仅本机访问（默认安全绑定 127.0.0.1）
jlc-xray-guard studio --root examples --port 8765

# 局域网多端协同（同 Wi-Fi 下 iPad / 手机扫码审板）
jlc-xray-guard studio --host 0.0.0.0 --port 8765 --root ~/Documents/LCEDA-Pro/projects
```
- 审板勾选记录自动保存在用户配置目录 `~/.jlc_xray_guard/reviews_db.json`，**不会在工程目录或 Git 仓库产生脏文件**。
- 支持直接将电脑上任意 `.epcb2` 或 `.epro2` 文件拖入浏览器画布零上传本地解析。

### 4.2 导出单文件离线审板报告（发给同事/审板人双击即看）
```bash
# 嵌入指定板卡，生成单文件离线 HTML
jlc-xray-guard bundle examples/esc_4in1_6layer_65x65 -o out/esc_4in1.audit.html

# 生成空白通用版（无内嵌工程，可拖入任意板卡离线审板）
jlc-xray-guard bundle --blank -o out/PCB_XRay_Audit_Studio.html
```

### 4.3 五大人工审板工作模式
1. **芯片逐脚核对（IC）**：按芯片引脚顺序高亮网络、显示跨阻容完整链路与一维步进水流（快捷键 `←` / `→` / `Space`）。
2. **多路复用同构找茬（同构）**：集成 6-Hop GED 差异列表 + **2×2 同比例尺自动旋转对齐分屏**，并排肉眼秒抓细微走线与器件摆放偏差。
3. **虚拟数字万用表（快捷键 `D`）**：基于提取的真实阻容感/二极管/TVS/MOSFET 极性与铜皮几何，在冷态断电模式下实时估算任意双焊盘间的通断蜂鸣、等效电阻、正反向二极管压降与等效电容。
4. **黄金测试向量（测试）**：分断电冷测 / 半上电 / 全上电阶段记录实测读数并导出 Markdown 审板报告。
5. **网络与 BOM 反查（网络 / BOM）**：按规格值（如 `100nF`、`4.7Ω`）反查全板同值器件分布与去耦覆盖。

---

## 5. 官方 `lceda-pro` 无头原生 DRC 桥接

```bash
# 1. 核对官方客户端路径、版本与桥接状态
jlc-xray-guard doctor

# 2. 在临时隔离副本上运行官方原生 DRC（原工程全程只读）
jlc-xray-guard drc examples/buck_40v3a_module --json
```

可通过环境变量或命令行覆盖客户端路径：
```bash
LCEDA_PRO_BIN="C:/Program Files/lceda-pro/lceda-pro.exe" jlc-xray-guard doctor
```

> **Windows 提示**：`lceda-pro.exe` 为 GUI 子系统二进制文件，直接在 PowerShell 交互终端输入 `lceda-pro --help` 可能不回显标准输出；通过管道（`lceda-pro --help | Out-String`）或使用本工具封装命令即可正常捕获完整 JSON。

---

## 6. 公开分享前的工程脱敏工具

向 GitHub、开源社区或第三方评审分享你的 `.eprj3` 工程前，建议使用内置脚本剥离个人账号 UUID 与文档头用户信息：

```bash
python tools/sanitize_project.py \
  --src /path/to/private_project \
  --dst /path/to/public_project \
  --name clean_public_project_name \
  --desc "Short technical description"
```

---

## 7. 常见问题排查（FAQ）

| 现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| `drc` 返回退出码 `4 (UNKNOWN)` | 本机未安装嘉立创 EDA 专业版 `v4.1.70+`，或未在 `PATH` 中 | 安装官方桌面端并配置 `LCEDA_PRO_BIN`，或使用无需客户端的 `audit` / `iso` 离线门禁 |
| PowerShell 输出中文乱码 | Windows 默认代码页 936 | 使用 `py -X utf8 -m jlc_xray_guard ...` 或执行 `chcp 65001` |
| 单板有意差异导致 `iso` 报 `FAIL` | 例如单颗公共 NTC 或调试接口仅接在一路上 | 核实确属有意设计后，通过 `--allow-diff <组>.<引脚>` 显式记录豁免项 |
