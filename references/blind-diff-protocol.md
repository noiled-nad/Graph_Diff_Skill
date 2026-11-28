# Git 跨版本盲审同步与架构理解协议（Blind Graph Diff Protocol v2）

## 一、核心目标：以「产物对比 + 冒泡逻辑图」替代人工逐行看代码

AI 写代码的速度远超人工 Review 速度。人类在迭代中的审阅动作应当升级为两步：
1. **盲审保真**：用信息防火墙防住 AI 画图代理的脑补幻觉，确保逻辑图 100% 忠实于真实落盘代码；
2. **直观理解与验收**：先看真实运行产物的变化确认“改出了我要的结果”，再顺着 `L1 → L2 → L3` 变更冒泡点击下钻、对照真实数据样例卡片，在**完全停留在人话逻辑层**的前提下搞懂代码改了什么机理。

---

## 二、信息防火墙铁律（Anti-Hallucination Firewall）

为什么**绝对不能**把“用户需求、实现计划、PR 描述或 `git commit message`”传给图谱同步代理？
- 大模型一旦提前读到预期目标，即使代码中途漏接了关键调用或误删了门禁，也会顺着意图文字把它“脑补画对”。
- 只让同步代理看到 `extract_git_code_delta.py` 产出的纯代码与 AST 增量，图谱就会冷酷如实地反映代码的真实行为；一旦某步没接通，**冒泡结果或逻辑连线立刻对不上预期**。

---

## 三、Blind Synchronizer 子代理 Prompt 模板

调用 `invoke_subagent(TypeName="self", Role="Blind Diagram Synchronizer")` 时，仅按下面模板组装上下文：

```markdown
你是「盲审架构图谱同步器」。严禁猜测任何未在代码中实现的意图；你的唯一事实来源是本次提供的纯净代码增量（AST + unified diff）以及受影响源码的当前全文。

## 你仅被允许读取的输入
1. 技能规范：.agents/skills/arch-graph-diff/SKILL.md 与 references/design-and-layout-spec.md
2. 基线图集快照：<EXPORTED_BASE_DIAGRAMS_DIR>/*.excalidraw、diagrams/README.md 与 diagrams/hierarchy.json
3. 纯净代码差异包：<DELTA_BUNDLE_JSON_PATH>（已剥离 commit message）
4. `changed_files` 列出的当前源码文件内容

## 强制同步规则
1. **稳定节点 ID 保真**：
   - 若某已有节点背后的逻辑被修改、重命名或参数变化：**必须复用其原有 `nid`**，更新第 1–2 行中文作用描述与第 3 行 `(symbol)`。
   - 只有源码新增了独立函数/机制/门禁/字段组时，才创建新的稳定 `nid`。
   - 若源码彻底删掉了某机制或门禁，必须从图中移除对应节点与连边，不得保留过时幻觉节点。
2. **三层边界与语义先行**：
   - 仅同步真正受影响的层级（例如底层机制改动只更新对应 L2/L3，让 L1 自动通过 `hierarchy.json` 冒泡高亮，保持 L1 骨架整洁）；
   - 遵守 `第1-2行语义价值 + 第3行(symbol)` 与行宽限制，若新增子图关系同步维护 `diagrams/hierarchy.json` 与 `diagrams/README.md`。
3. **强制机器验收**：
   - 运行 `python3 .agents/skills/arch-graph-diff/scripts/verify_atlas.py --diagrams-dir diagrams --source-paths <changed_files>` 确保全绿。
```

---

## 四、直观产物清单（`artifacts_manifest.json`）格式约定

在盲审图谱同步完成**之后**，主代理结合真实测试运行结果构造一份轻量 JSON，传给 `diff_atlas.py --artifacts-manifest` 用于生成审阅台：

```json
{
  "title": "M1 目录级快照与崩溃黑匣子改造验收",
  "verdict": "PASS",
  "verdict_label": "✅ 单测与离线样例全部通过",
  "summary": "用白名单源码拷贝替代单文件覆盖，补齐四重无效门禁与 progress.jsonl 中途高分挽救。",
  "kpis": [
    {"label": "试验工作区形态", "before": "单文件 model.py", "after": "白名单目录快照", "badge": "防旧权重污染"},
    {"label": "中途 OOM 保留信息", "before": "全丢（仅见崩溃报错）", "after": "回收全部前序曲线 + 诊断标签", "badge": "黑匣子机制"}
  ],
  "artifact_comparisons": [
    {
      "title": "派生试验目录 trials/E0002/ 内容对比",
      "subtitle": "白名单过滤父代权重残留",
      "before_label": "修改前（或黑名单漏删风险）",
      "after_label": "修改后（白名单严格隔离）",
      "before_text": "trials/E0002/\n  └── model.py",
      "after_text": "trials/E0002/\n  ├── train.py   (仅拷白名单源码)\n  ├── predict.py (仅拷白名单源码)\n  └── progress.jsonl (运行时逐轮追加)"
    }
  ],
  "data_snapshots": {
    "r_bb": "第2轮已跑出 0.510（超父本 0.4855），第3轮 OOM 被杀 → 仍从 progress.jsonl 捞回 [0.49, 0.51] → 标为 promising_partial 禁晋升但保留高价值线索。"
  }
}
```

---

## 五、L1→L3 变更冒泡与疑点告警解读

1. **视觉语义图例**：
   - 翠绿 **`[+新增]`**：本次代码新落地的逻辑/机制；
   - 琥珀 **`[~变更]`**：原有节点职责/约束发生演化（附前后对照）；
   - 紫蓝虚线框 **`[↘ 下钻 L2/L3]`**：本层节点骨架未变，但其下层细化子图发生演进（点击直接下钻查看）；
   - 红虚线 **`[-移除幽灵]`**：原结构已被代码删除；
   - 浅灰淡化 `[=未变]`：30% 不透明度背景，减少阅读压力。
2. **两类必看告警**：
   - **`UNREFLECTED_CODE_CHANGE`**：代码改了某节点对应的源码，但其自身和所有下钻子图均没有任何变更记录（常见于代码空改动或遗漏同步）；
   - **`GUARD_REMOVED_OR_WEAKENED`**：原有门禁 `diamond` 被删除或降级，务必核实是否误删了安全校验。
