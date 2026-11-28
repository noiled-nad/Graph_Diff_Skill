---
name: arch-graph-diff
description: >-
  Use this skill when initializing a decoupled 3-layer Excalidraw architecture atlas (L1/L2/L3)
  with value-first labels and parenthesized source symbols, when synchronizing diagrams after a
  git commit or worktree edit using a prompt-firewalled blind subagent, or when generating a visual
  and structural Graph Diff for rapid architectural review.
---

# Arch Graph & Blind Diff（三层语义图谱 + 产物看板 + 冒泡图 Diff 工作流）

应对 AI 高速产码后的审阅瓶颈：**不靠人工逐行看代码跟上节奏，而是用「直观产物对比看板 + 人话冒泡逻辑图 Diff + 真实数据样例」完成因果理解和最终验收**。

1. 初始化仓库时，生成**三层完全解耦、100% 覆盖源码**、先讲人话价值再括号标符号的 Excalidraw 图集，并在 `diagrams/hierarchy.json` 声明 `L1 → L2 → L3` 下钻链路；
2. 每次代码演进（Git commit 或工作区改动）后，通过**信息防火墙**只把纯代码差异喂给隔离的**盲审子代理（Blind Subagent）**同步图谱，再用确定性脚本算出带**变更冒泡下钻（Bubble-Up）**、**直观产物看板**与**真实数据快照**的交互式 HTML 审阅台。

---

## 工作模式一：初始化三层架构图集（`init`）

严格按四阶段流水线推进，完整设计规范与坐标表见 [design-and-layout-spec.md](./references/design-and-layout-spec.md)。

### 阶段 1：三层解耦拆分与层级映射（Design & Split）
| 层级 | 文件命名 | 严格职责边界 | 禁止混入 |
|---|---|---|---|
| **L1** | `L1_01_*.excalidraw` | 问题张力、7 步闭环主轴、算力/防作弊顶翼、演进路线对照 | 单函数参数、Schema 逐字段明细 |
| **L2** | `L2_01..NN_*.excalidraw` | 按核心子系统拆图：多文件协作、存储/提示词/路由/沙盒接口契约 | 单变量公式阈值、底层行级补丁细节 |
| **L3** | `L3_01..NN_*.excalidraw` | 数据结构全字段词典、精确数学公式与悖论、晋升回滚锁、攻防对抗矩阵 | 高层闭环复述 |

同步建好两份索引文件：
- `diagrams/README.md`：**100% 源码模块 → L2 → L3 覆盖映射表**；
- `diagrams/hierarchy.json`：声明 `{ "L1_xxx.excalidraw": { "node_id": "L2_yyy.excalidraw" }, ... }`，让审阅台支持点击下钻与变更冒泡。

### 阶段 2：内容填充（Value-First + 括号查码）
每个节点严格遵守 `1..3` 行短文本规则（禁止大段文字）：
- **第 1–2 行**：用直白中文说明**干什么用 / 解决什么工程痛点 / 有何价值**。
- **第 3 行**：在括号 `(...)` 内标出**精确的函数名、字段名或常量名**（供定位使用）。
- **字数与行宽硬上限**（按 `fs=13`，ASCII 计 1 单位，中文计 2 单位）：`rectangle <= 38`，`ellipse <= 34`，`diamond <= 30`。

### 阶段 3：组合排布（确定性主轴 + 有序分支 + 外围零交叉走廊）
使用可复用绘图库 [canvas_builder.py](./scripts/canvas_builder.py) 生成：
- **图元分工**：`ellipse` 为核心引擎/状态枢纽；`diamond` 为门禁裁决/风险悖论/条件判断；`rectangle` 为具体机制/字段组/对照项。`roughness=0`、`fontFamily=5`。
- **线型分级**：`kind="spine"`（3px 加粗实线，编号 `①→⑦` 串联主轴）；`kind="trib"`（1.8px 细线，列对齐或左树干挂靠主轴两侧）；`kind="loop"`（2px 虚线，专用外廊 `corridor_x`/`corridor_y`/`abs_mids` 绕行，**零穿卡、零穿标题**）。
- **稳定节点 ID（关键）**：每个节点使用语义稳定的 `nid`（如 `s2`、`c4a_1`、`u3`），保障跨 commit 图谱精准匹配与冒泡下钻。

### 阶段 4：机械完整性校验（Validation）
每次生成或修改图集后，必须运行 [verify_atlas.py](./scripts/verify_atlas.py)：

```bash
python3 .agents/skills/arch-graph-diff/scripts/verify_atlas.py \
  --diagrams-dir diagrams \
  --source-paths <核心源码文件或目录...>
```

---

## 工作模式二：Git 跨版本盲审同步与演进审阅面板（`sync-and-diff`）

核心铁律：**绝不把用户需求、开发计划或 commit message 喂给画图代理**；审阅交付给人类时，把**真实运行产物变化**与**冒泡逻辑图 Diff**同屏呈现，辅助人类免读代码理解全貌。具体协议见 [blind-diff-protocol.md](./references/blind-diff-protocol.md)。

### 第 1 步：提取纯净代码增量（建立信息防火墙）
运行 [extract_git_code_delta.py](./scripts/extract_git_code_delta.py)，只提取代码 diff 与 Python AST 结构变化（剥离 commit message）：

```bash
python3 .agents/skills/arch-graph-diff/scripts/extract_git_code_delta.py \
  --repo . \
  --base HEAD \
  --target WORKTREE \
  --diagrams-dir diagrams \
  --out /tmp/delta_bundle.json \
  --export-base-diagrams /tmp/base_diagrams
```

### 第 2 步：启动盲审图谱同步子代理（Blind Synchronizer）
调用 `invoke_subagent(TypeName="self", Role="Blind Diagram Synchronizer")`：
- **严格仅允许传入**：本 `SKILL.md` + `./references/blind-diff-protocol.md`、`/tmp/base_diagrams`、`/tmp/delta_bundle.json`、`changed_files` 当前源码。
- **严禁传入**：用户需求描述、实现计划、PR 描述、`git log` 提交信息。
- 子代理保持已有概念的 `nid` 稳定，按真实改码同步 `diagrams/*.excalidraw`（必要时同步 `diagrams/hierarchy.json`），并运行 `verify_atlas.py`。

### 第 3 步：装配「产物清单」并渲染架构演进审阅面板 v2
在测试与演示跑通后，整理一份 `artifacts_manifest.json`（包含：`title`、`verdict`、`kpis`、`artifact_comparisons` 目录/账本前后对比、`data_snapshots` 挂载在变动节点 `nid` 上的真实运行样例），传给 [diff_atlas.py](./scripts/diff_atlas.py)：

```bash
python3 .agents/skills/arch-graph-diff/scripts/diff_atlas.py \
  --base-dir /tmp/base_diagrams \
  --target-dir diagrams \
  --hierarchy diagrams/hierarchy.json \
  --delta-bundle /tmp/delta_bundle.json \
  --artifacts-manifest /tmp/artifacts_manifest.json \
  --excalidraw-diff-dir /tmp/diff_diagrams \
  --html-out <orca_scratch_dir>/graph-diff.html
```

### 第 4 步：看产物 + 看逻辑图完成验收理解
1. **先看上区「直观产物看板」**：看目录结构、输出 JSON 字段、测试结果和关键指标对比是否符合预期；
2. **再看中区「L1 全局冒泡总图」**：原本清爽不改动，哪块子系统下层发生了变更，L1 对应节点亮起紫色虚线光圈 **`[↘ 下钻 L2_xx]`**；想搞懂它怎么实现的，**点一下节点即可逐层下钻到 L2 / L3**；
3. **结合「真实数据样例」秒懂逻辑**：每个新增/修改/冒泡节点下方直接附带一行具体运行样本（如 `中途 OOM → 从 progress.jsonl 捞回 [0.49, 0.51]`），靠具象数字吃透新逻辑。

---

## 脚本工具速查

| 脚本 | 职责 |
|---|---|
| [canvas_builder.py](./scripts/canvas_builder.py) | 确定性图谱画布库（稳定 `nid`、单位校验与 Liang-Barsky 零交叉校验） |
| [verify_atlas.py](./scripts/verify_atlas.py) | 校验三层图完整性、`(symbol)` 锚点、几何间距与源码 AST 覆盖率 |
| [extract_git_code_delta.py](./scripts/extract_git_code_delta.py) | 提取纯净 `git diff` + AST 增删改与受影响图谱（屏蔽 commit message） |
| [diff_atlas.py](./scripts/diff_atlas.py) | 计算多轮 Graph Diff、`L1→L3` 冒泡下钻、疑点告警与带产物看板/数据样例的 HTML 审阅台 |
