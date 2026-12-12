# 技术架构说明（ARCHITECTURE）

## 1. 设计哲学：极简、直读、零样板、说改就改

`jlc-eda-xray-guard` 刻意避开重型插件框架与冗长 MCP/RPC 协议样板，采用**纯 Python 标准库 + 原生 HTML5 Canvas** 的扁平四层架构（计算密集规则后续可随时无缝接入 C++ 共享库加速）：
1. **零配置门槛**：克隆即跑，无需配 JSON 协议、无需装第三方包；
2. **极速可迭代**：模块边界清晰，工程师或 AI 修改任意规则后 **0.2 秒内**即可在 6 层 255 件真实实板上完成验证；
3. **只读隔离安全**：离线分析直读文件；涉及官方原生 DRC 时一律克隆到临时目录运行无头 `lceda-pro` 后销毁。

```text
+-----------------------------------------------------------------------+
| Layer 4: Interfaces                                                   |
|   cli.py (jlc-xray-guard) | __init__.py (Direct Python SDK)           |
+-----------------------------------------------------------------------+
| Layer 3: Interactive Visualization & Isolated Native Bridge           |
|   studio_server.py | bundler.py | web/* (Canvas X-Ray / DMM)          |
|   lceda_bridge.py (temp-cloned official `lceda-pro --headless` DRC)   |
+-----------------------------------------------------------------------+
| Layer 2: Deterministic Verification Engines (Python / C++ Ready)      |
|   rules_gate.py (2mm Spatial Hash · 10 rules: 90°/acute/DFM + JSON)   |
|   isomorphism.py (G45 6-Hop Full-Chain Multi-Channel GED Verifier)    |
+-----------------------------------------------------------------------+
| Layer 1: EasyEDA Pro V3 Document Parser                               |
|   epcb_parser.py (.eprj3 / .epcb2 / .epro2 journal replay -> BoardData)|
+-----------------------------------------------------------------------+
```

---

## 2. 关键实现细节

### 2.1 EasyEDA Pro V3 `edoc` 日志重放（`epcb_parser.py`）
- **防误切分**：使用 `json.JSONDecoder.raw_decode` 流式解析 `headerJson||bodyJson|`，避免属性值中含 `|` 字符导致截断；
- **墓碑重放**：对同一 `(type, id)`，空 body `{}` 删除先前记录，仅保留存活图元；
- **多尺度坐标统一**：常规 PCB 图元为 `mil`（`× 0.0254` 转 `mm`），动态铺铜 `POURED.pourFill` 为 `10-mil`（`× 0.254` 转 `mm`），底层贴片封装自动执行 X 镜像与旋转矩阵还原。

### 2.2 6-Hop 多路复用全链路同构算法（`isomorphism.py`）
采用**网络名无关的规范化子图签名**：自动聚类多通道器件（`U_M1..4`、`U_DRV1..4`、`Q_1UH..4UH` 等）→ 从同编号引脚出发跨无源件递归遍历最多 `6` 跳至电源轨或终端芯片 → 生成包含封装、标称值、二极管 `A(+)/K(-)` 极性与 MOSFET `G/D/S` 端子的规范边标签 → 以多数通道共识为基准计算多重集图编辑距离（GED）。412 引脚实测耗时仅 **`15.9 ms`**。

### 2.3 2 mm 空间哈希 + 惰性锚点几何检查（`rules_gate.py`）
对全板过孔与旋转焊盘建立 `2 mm` 空间哈希桶，且仅对夹角落入疑似区间（`85°–95°` 或 `< 78°`）的顶点才做焊盘/过孔/实心铜皮包络判定：6 层 2,348 走线、1,026 过孔实测仅 **`10.6 ms`**，且在 255 件高密量产板上保持 **0 误报**。

### 2.3.1 P0 离线 DFM 规则包（7 条，合计 10 条）
在几何/同构引擎之上新增确定性制造规则，全部复用同一 `2 mm` 空间哈希与 `0.005 mm` 吸附常量：

| 规则 | 判据 | 数据来源 |
| :--- | :--- | :--- |
| `GEOM-NON-OCTILINEAR` | 走线方向非 0/45/90°（`5 µm` 轴向吸附后） | `lines[]` |
| `GEOM-NARROW-TRACE` | 线宽 `< 0.127 mm` 报 WARN，`< 0.090 mm` 报 ERROR | `lines[].w` |
| `TOPO-SAME-NET-OVERLAP` | 同网同层共线重叠 `> 0.020 mm` | `lines[]` |
| `TOPO-DANGLING-STUB` | G43：端点不接同网焊盘/过孔/铜皮/走线（含 T 接入射检测） | `lines/pads/vias/fills/pours` |
| `GEOM-VIA-ANNULAR-WALL` | 环宽 `< 0.075 mm` 或孔壁距 `< 0.300 mm` | `vias[].d/hole` |
| `GEOM-EDGE-CLEARANCE` | 铜到板框 `< 0.300 mm`（板框分桶 + bbox 预筛 + 旋转焊盘局部坐标系） | `outline/lines/vias/pads` |
| `GEOM-VIA-IN-PAD` | R1：短边 `≤ 0.60 mm` 焊盘内打孔（面积 `≥ 1.80 mm²` 的散热盘豁免） | `pads[]/vias[]` |

阈值集中在 `rules_gate.py` 顶部常量（`SNAP_EPS_MM`、`MIN_TRACE_WARN_MM`、`VIA_ANNULAR_MIN_MM` 等），`audit` 命令提供 `--min-trace-warn / --min-trace-error / --via-annular / --via-wall / --edge-clearance / --same-net-overlap / --snap-eps` 覆盖，`summary.thresholds` 回显生效值。

### 2.4 与官方 `lceda-pro` 客户端的职责分工
日常改线查错、CI 门禁与 AI 迭代全部走本地纯 Python 离线引擎（毫秒级反馈）；仅在最终出厂签字时通过 `lceda_bridge.py` 隔离调用一次官方 `lceda-pro --headless` 跑原生 DRC 盖章，把速度和准确度同时拉到极致。
