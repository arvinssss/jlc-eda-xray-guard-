# 多模型厂商兼容性与复现记录（MODEL BENCHMARK）

本表用于记录使用**同一作品版本**与**同一组标准测试样例**，在不同模型厂商与 Agent 宿主环境下的实测通过情况。每次实测均须附带可复现命令与真实输出摘要。

## 固定测试套件（3+1 标准样例）

| 样例 ID | 工程路径 | 场景类型 | 验收命令 | 预期退出码与关键断言 |
| :--- | :--- | :--- | :--- | :--- |
| `Case-1` | `examples/buck_40v3a_module` | 正常 · 轻量电源模块 | `jlc-xray-guard audit examples/buck_40v3a_module --json` | `exit 0`, `pass: true`, `errors: 0` |
| `Case-2` | `examples/esc_4in1_6layer_65x65` | 正常 · 6 层 4 路高密板 | `jlc-xray-guard audit examples/esc_4in1_6layer_65x65 --allow-diff U_M*.9 --json` | `exit 0`, `pass: true`, `iso_pins_identical: 411`, `iso_fatal_errors: 0` |
| `Case-3` | `examples/fault_injection_demo` | 异常 · 90° + CH2 错连拦截 | `jlc-xray-guard audit examples/fault_injection_demo --allow-diff U_M*.9 --json` | `exit 2`, `pass: false`, `ortho_90_errors: 1`, `iso_fatal_errors >= 1` |
| `Case-4` | `examples/esc_single_40x40` | 真实旧板 · 历史几何缺陷检出 | `jlc-xray-guard audit examples/esc_single_40x40 --json` | `exit 2`, `ortho_90_errors: 2`, `warnings: 6` |

---

## 厂商实测记录表（按实测补齐，未测项保持 `待测`）

| 厂商 | 模型名称与版本 | Agent 宿主 / 调用方式 | 测试版本 (Git Tag/SHA) | Case-1 | Case-2 | Case-3 | Case-4 | 备注 / 复现日志链接 |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| 无模型（纯确定性引擎） | N/A（Python 3.10+） | CLI / `unittest` | `v0.1.0` | ✅ PASS | ✅ PASS | ✅ PASS | ✅ PASS | 离线确定性基线，0 Token 消耗 |
| Google | *(填写具体模型版本)* | Antigravity + CLI | — | 待测 | 待测 | 待测 | 待测 | — |
| Anthropic | *(填写具体模型版本)* | Claude Code + CLI | — | 待测 | 待测 | 待测 | 待测 | — |
| DeepSeek | *(填写具体模型版本)* | CLI / Python | — | 待测 | 待测 | 待测 | 待测 | — |
| Alibaba Qwen | *(填写具体模型版本)* | QwenCode + CLI | — | 待测 | 待测 | 待测 | 待测 | — |
