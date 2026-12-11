# 技术架构说明（ARCHITECTURE）

## 1. 设计目标与分层解耦

`jlc-eda-xray-guard` 采用**“确定性静态/物理护栏下沉 + 交互可视化 + 官方 CLI/MCP 互补”**的四层架构，使同一套工具同时服务于：
1. **硬件工程师本地与局域网审板**（零依赖、秒启动）；
2. **CI/CD 自动化回归门禁**（严格退出码与结构化 JSON）；
3. **AI Coding Agent 闭环排障**（无论驱动模型为旗舰推理模型还是轻量模型，均可依据精确坐标诊断单完成定位与复验）。

```text
+-----------------------------------------------------------------------+
| Layer 4: Interfaces                                                   |
|   cli.py (jlc-xray-guard) | mcp_server.py (JSON-RPC 2.0 stdio)        |
+-----------------------------------------------------------------------+
| Layer 3: Interactive Visualization & Isolated Native Bridge           |
|   studio_server.py | bundler.py | web/* (Canvas X-Ray / DMM)          |
|   lceda_bridge.py (temp-cloned official `lceda-pro --headless` DRC)   |
+-----------------------------------------------------------------------+
| Layer 2: Deterministic Verification Engines                           |
|   rules_gate.py (GEOM-ORTHO-90 / GEOM-ACUTE-TRAP + Diagnostic JSON)   |
|   isomorphism.py (G45 6-Hop Full-Chain Multi-Channel GED Verifier)    |
+-----------------------------------------------------------------------+
| Layer 1: EasyEDA Pro V3 Document Parser                               |
|   epcb_parser.py (.eprj3 / .epcb2 / .epro2 journal replay -> BoardData)|
+-----------------------------------------------------------------------+
```

---

## 2. 关键实现细节

### 2.1 EasyEDA Pro V3 `edoc` 日志重放（`epcb_parser.py`）
EasyEDA Pro 的 `.epcb2` 文件由多个 `DOCHEAD` 分节（`SYMBOL` / `DEVICE` / `FOOTPRINT` / `PCB`）组成，每行采用 `headerJson||bodyJson|` 追加日志格式：
- **防误切分**：使用 `json.JSONDecoder.raw_decode` 流式解析，避免字符串属性值（如 `source`）内嵌 `|` 字符导致截断；
- **墓碑重放**：对同一 `(type, id)`，空 body `{}` 删除先前记录，仅保留最终存活图元；
- **多尺度坐标统一**：常规 PCB 图元单位为 `mil`（`× 0.0254` 转 `mm`），动态铺铜 `POURED.pourFill` 单位为 `10-mil`（`× 0.254` 转 `mm`），底层贴片封装同步执行 X 镜像与旋转矩阵还原，确保全板焊盘坐标与实物一致。

### 2.2 6-Hop 多路复用全链路同构算法（`isomorphism.py`）
传统网表比对无法直接比较跨通道重命名后的网络（如 `M1_GH_U` vs `M2_GH_U`）。本引擎采用**网络名无关的规范化子图签名**：
1. 自动按位号模式与器件型号/脚数将多通道元件聚类（如 `U_M1..4`、`U_DRV1..4`、`Q_1UH..4UH`、`J_M1..4`）；
2. 从每个聚类成员的同编号引脚出发，忽略局部网络名差异，跨无源器件（`R / C / L / D / TVS / NTC`）深度遍历最多 `6` 跳，直至抵达电源轨（`GND / VBAT / +3V3` 等）或终端芯片/连接器；
3. 对每个节点的终端类型、标称值、封装、二极管 `A(+)/K(-)` 极性、MOSFET `G/D/S` 端子生成规范化边标签；
4. 取多数通道共识为基准，计算各通道引脚的多重集图编辑距离（Multiset GED）：任何非零项即代表真实拓扑/器件值/极性失配。

### 2.3 锚点感知几何检查（`rules_gate.py`）
朴素的走线夹角统计会在大面积 MOSFET/电感矩形焊盘与实心铜条内部产生大量假阳性直角告警。`check_trace_geometry` 先构建旋转焊盘包络、过孔圆域与同层实心铜皮多边形的锚点索引，仅对**真实游离在自由布线区的 90° 折弯与 `< 78°` 锐角铜皮结**报出精确毫米坐标与修改建议。

### 2.4 与官方 `lceda-pro --mcp` 的职责边界
嘉立创 EDA 专业版客户端（`v4.1.70+`）已内置 `lceda-pro --mcp stdio/http`，覆盖底层编辑器打开、会话管理与扩展 API 执行。本项目**不重复封装底层编辑原语**，而是专注于官方尚未提供的**离线物理/拓扑审计、6-Hop 同构、冷态虚拟万用表与隔离只读验证护栏**，使双 MCP 协同架构清晰、无职责重叠。
