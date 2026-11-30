---
name: arch-graph-diff
description: >-
  Use this skill when initializing a decoupled 3-layer Excalidraw architecture atlas (L1/L2/L3)
  with value-first labels and parenthesized source symbols, when synchronizing diagrams after a
  git commit or worktree edit using a prompt-firewalled blind subagent, or when generating a visual
  and structural Graph Diff for rapid architectural review.
---

# Arch Graph & Blind Diff（金字塔分层图谱 + 盲审同步 + 人类友好审阅台）

应对 AI 高速产码后的审阅瓶颈：**不靠人工逐行看代码，而是按金字塔结构（结论先行、以上统下、归类分组、逻辑递进）并用直观白话，把“改了什么、解决了什么老问题、为什么这样改”逐层讲清楚**。

1. 初始化仓库时，按**严格单父节点从属树**生成三层图集（`L1 → L2 → L3`，详略有度、100% 覆盖源码），节点先用白话讲清功能再括号标源码符号，并在 `diagrams/hierarchy.json` 声明 `L1 → L2 → L3` 从属关系；
2. 每次代码演进（Git commit 或工作区改动）后，通过**信息防火墙**只把纯代码差异喂给隔离的**盲审子代理（Blind Subagent）**同步图谱，再装配面向人类审阅者的金字塔式交互 HTML 审阅台。

---

## 核心原则：金字塔结构 + 去黑话

1. **结论先行**：审阅台最上方先给「1 句话总结论 + 对应原始问题与设计的 2–4 组分组卡片」，每张子图顶部先给「本层 1 句话结论」。
2. **以上统下（严格单父节点从属树 + 详略有度）**：
   - `L1`：只讲系统分成哪几大块、哪几块有改动（不堆内部辅助函数、字段或参数细节）；
   - `L2`：只讲单个模块从头到尾的步骤与改动（严格归属于 L1 某一个父节点）；
   - `L3`：只展开某一步的具体拦截规则、边界条件或保存字段（**数据结构/字段随各自所属流程分支下钻展开，禁止把所有 Schema 横向拼成独立大表**）。
3. **归类分组与去冗余**：图上用极简白话看结构变化；图下给出精简的「环节 | 改前 → 改后 | 具体例子」对照表（不复读图上文字、不暴露内部 node ID、不铺开十几张零散小卡）；逐节点 / 连边原始 Diff 默认折叠，点击图上节点再按需展开定位。
4. **逻辑递进**：所有清单、对照表和展开后的逐节点 Diff 都严格按流程顺序（画布从上到下、从左到右 `(round(y/140), x)`）排列，禁止按内部 ID 字母序乱排。
5. **去黑话（Plain-Language Rule）**：面向人类审阅，减少僵硬的计算机术语，**禁用**「契约、合同、载荷、协议、互斥接管、路径键、双模式、抗错原子、归因执行阶段、黑匣子」等抽象黑话；直接写清“放入哪类文件、检查什么条件、拦住什么错误、存进哪个字段”，括号 `(symbol)` 严格仅作末尾查码锚点。

---

## 工作模式一：初始化三层架构图集（`init`）

完整设计规范与坐标表见 [design-and-layout-spec.md](./references/design-and-layout-spec.md)。

### 阶段 1：严格从属树拆分与详略控制（Design & Split）
| 层级 | 文件命名 | 严格职责与详略边界 | 禁止混入 |
|---|---|---|---|
| **L1** | `L1_01_*.excalidraw` | 整体流程主闭环、入口/回放边界、哪几块发生了演进 | 内部函数参数、目录白名单规则、逐字段明细 |
| **L2** | `L2_01..NN_*.excalidraw` | 单父节点下的模块主步骤（如工作区准备、评测核分、裁决保存）与分支改动 | 具体正则/数值边界、JSON 逐字段清单 |
| **L3** | `L3_01..NN_*.excalidraw` | 所属 L2 某一步的具体规则、边界条件、异常兜底与读写字段说明 | 跨分支无关字段混拼、高层主闭环复述 |

同步建好两份索引文件：
- `diagrams/README.md`：**100% 源码文件 → L2 → L3 覆盖与从属映射表**；
- `diagrams/hierarchy.json`：声明严格单父节点从属映射 `{ "L1_xxx.excalidraw": { "node_id": "L2_yyy.excalidraw" }, ... }`，保障每张下层子图只归属于上一层的某一个具体节点。

### 阶段 2：内容填充（白话先讲用途 + 括号查码）
每个节点严格遵守 `1..3` 行短文本规则（禁止黑话和大段文字）：
- **第 1–2 行**：用日常直观语言说清**这一步干什么 / 解决什么问题 / 拦住什么风险**；
- **第 3 行**：在括号 `(...)` 内标出**精确的函数名、字段名或文件名**（供定位代码）；
- **字数与行宽硬上限**（按 `fs=13`，ASCII 计 1 单位，中文计 2 单位）：`rectangle <= 38`，`ellipse <= 34`，`diamond <= 30`。

### 阶段 3：组合排布（确定性主轴 + 有序分支 + 零交叉走线）
使用 [canvas_builder.py](./scripts/canvas_builder.py) 生成：
- **图元分工**：`ellipse` 为流程核心环节/处理步骤；`diamond` 为判断/拦截门槛；`rectangle` 为动作说明/输入输出/记录项。`roughness=0`、`fontFamily=5`。
- **线型分级**：`kind="spine"`（3px 加粗实线，串联主流程）；`kind="trib"`（1.8px 细线，挂靠支线）；`kind="loop"`（2px 虚线，外围走廊绕行，**零穿卡、零穿标题**）。
- **稳定节点 ID（关键）**：使用语义稳定的 `nid` 跨版本匹配，并在 UI 审阅层隐藏技术 ID、优先展示人话标题。

### 阶段 4：机械完整性校验（Validation）
每次生成或修改图集后，运行 [verify_atlas.py](./scripts/verify_atlas.py)：

```bash
python3 .agents/skills/arch-graph-diff/scripts/verify_atlas.py \
  --diagrams-dir diagrams \
  --source-paths <核心源码文件或目录...>
```

---

## 工作模式二：Git 跨版本盲审同步与金字塔审阅台（`sync-and-diff`）

核心铁律：**绝不把用户需求、开发计划或 commit message 喂给画图代理**；盲审图谱完成后，由主代理装配 `artifacts_manifest.json`（含 `executive_summary`、`diagram_briefs` 等），把经代码验证的结构改动和最初问题/设计意图对齐呈现给人类。具体协议见 [blind-diff-protocol.md](./references/blind-diff-protocol.md)。

### 第 1 步：提取纯净代码增量（建立信息防火墙）
运行 [extract_git_code_delta.py](./scripts/extract_git_code_delta.py)，只提取源码定义/修改的 AST 增量与 unified diff（剥离 commit message 与无关调用名）：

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
- **严格仅允许传入**：本 `SKILL.md` + `./references/*`、`/tmp/base_diagrams`、`/tmp/delta_bundle.json`、`changed_files` 当前源码；
- **严禁传入**：用户需求描述、实现计划、PR 描述、`git log` 提交信息；
- 子代理保持稳定 `nid`、严格单父节点从属树与去黑话规则，同步图谱并运行 `verify_atlas.py`。

### 第 3 步：装配「金字塔审阅清单」并生成 HTML 审阅台
整理 `artifacts_manifest.json`（包含：`executive_summary` 顶部总结论与问题-方案分组卡片、`diagram_briefs` 每层一句话结论与按流程排列的精简对照表、`kpis`、`artifact_comparisons`、必要 `data_snapshots`），运行 [diff_atlas.py](./scripts/diff_atlas.py)：

```bash
python3 .agents/skills/arch-graph-diff/scripts/diff_atlas.py \
  --base-dir /tmp/base_diagrams \
  --target-dir diagrams \
  --hierarchy diagrams/hierarchy.json \
  --delta-bundle /tmp/delta_bundle.json \
  --artifacts-manifest /tmp/artifacts_manifest.json \
  --html-out <orca_scratch_dir>/graph-diff.html
```

### 第 4 步：按金字塔顺序快速 Review 验收
1. **先看最上方「结论总览」**：10 秒内对齐本次解决了哪些老问题、哪块代码没动，以及 2–4 组改动归类（可直接点卡片跳转到对应分支图）；
2. **再看「L1 全局图 → 从属分支图」**：默认先看完整的 L1 全貌，沿缩进从属树下钻到受影响的 L2 / L3，配合顶部「本层一句话结论」和「叠加 Diff / 左右对照」看清结构变化；
3. **对照图下精简流程表**：按流程顺序读完「环节 | 改前 → 改后 | 具体例子」；只有想深挖细节时再点图上节点或展开「逐节点原始 Diff」。

---

## 脚本工具速查

| 脚本 | 职责 |
|---|---|
| [canvas_builder.py](./scripts/canvas_builder.py) | 确定性图谱画布库（稳定 `nid`、行宽校验与零交叉走线） |
| [verify_atlas.py](./scripts/verify_atlas.py) | 校验图集完整性、`(symbol)` 锚点、几何间距与源码覆盖率 |
| [extract_git_code_delta.py](./scripts/extract_git_code_delta.py) | 提取纯净 `git diff` + AST 定义/改写增量与受影响图谱（屏蔽 commit message） |
| [diff_atlas.py](./scripts/diff_atlas.py) | 计算从属树 Graph Diff、高亮聚焦与金字塔结构 HTML 审阅台 |
