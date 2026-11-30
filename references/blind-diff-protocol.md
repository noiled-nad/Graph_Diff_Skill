# Git 跨版本盲审同步与金字塔审阅协议（Blind Graph Diff Protocol v3）

## 一、核心目标：盲审保真 + 金字塔表达

AI 写代码的速度远超人工逐行 Review 速度。审阅流程分成严格隔离的两步：
1. **盲审图谱同步（只看纯代码）**：用信息防火墙防住画图代理的脑补幻觉，确保图谱节点与连线 100% 忠实于真实落盘代码；
2. **金字塔审阅台装配（面向人类对齐）**：在盲审通过之后，主代理编写 `artifacts_manifest.json`，把已验证的代码变动按**结论先行、以上统下、归类分组、逻辑递进**整理成通俗人话，帮助审阅者对照最初问题与设计快速验收。

---

## 二、信息防火墙铁律（Anti-Hallucination Firewall）

为什么**绝对不能**把“用户需求、实现计划、PR 描述或 `git commit message`”传给图谱同步代理？
- 大模型一旦提前读到预期目标，即使代码中途漏接了关键调用或误删了检查，也会顺着意图文字把它“脑补画对”。
- 只让同步代理看到 `extract_git_code_delta.py` 产出的纯代码与 AST 定义/改写增量，图谱就会如实反映真实代码；一旦某步没接通，**冒泡或结构变化立刻暴露**。

---

## 三、Blind Synchronizer 子代理 Prompt 模板

调用 `invoke_subagent(TypeName="self", Role="Blind Diagram Synchronizer")` 时，仅传入以下受限上下文：

```markdown
你是「盲审架构图谱同步器」。严禁猜测任何未在代码中实现的意图；你的唯一事实来源是本次提供的纯净代码增量（AST + unified diff）以及受影响源码的当前全文。

## 仅允许读取的输入
1. 技能规范：.agents/skills/arch-graph-diff/SKILL.md 与 references/design-and-layout-spec.md
2. 基线图集快照：<EXPORTED_BASE_DIAGRAMS_DIR>/*.excalidraw、README.md 与 hierarchy.json
3. 纯净代码差异包：<DELTA_BUNDLE_JSON_PATH>（已剥离 commit message）
4. `changed_files` 列出的当前源码全文

## 强制同步规则
1. **稳定节点 ID 与未改分支保真**：
   - 未受代码影响的分支图（如无变更文件对应模块）必须保持逐字节一致。
   - 已有概念被修改或重命名时复用原 `nid`；只有源码新增独立步骤/检查时才新增 `nid`。
   - 原有节点文字/位置未受代码变化影响的，保持原字不改。
2. **严格从属树与去黑话**：
   - 保持 `L1 → L2 → L3` 单父节点从属结构，规则与字段放到各自所属流程分支下。
   - 全程用直观日常中文描述，禁用「契约、合同、载荷、协议、互斥接管、路径键、双模式、抗错原子、归因执行阶段、黑匣子、初码、终态」等黑话。
   - 遵守 `1..3` 行短文本、行宽上限与末尾 `(symbol)` 锚点规范。
3. **强制机器验收**：
   - 运行 `verify_atlas.py --diagrams-dir ... --source-paths ... --min-symbol-coverage 100` 确保全绿。
```

---

## 四、审阅清单（`artifacts_manifest.json`）金字塔格式约定

在盲审图谱同步**完成且通过校验之后**，主代理构造 `artifacts_manifest.json` 传给 `diff_atlas.py --artifacts-manifest`：

```json
{
  "title": "recevo M1（HEAD → STAGED）架构演进审阅",
  "verdict": "PASS",
  "verdict_label": "独立审查 APPROVED · 29/29 单测全过 · 8 张从属树图 100% 校验",
  "summary": "1 句话概述本次改动的总体目标和范围。",
  "executive_summary": {
    "headline": "结论先行：1 句话讲清本次改动解决了什么核心问题、整体是否安全可用。",
    "unchanged_boundary": "未改动边界：demo.py、deepseek.py、replay.py 零改动。",
    "groups": [
      {
        "title": "1. 改动归类标题",
        "problem": "老做法有什么问题或风险",
        "solution": "本次代码怎么改的（直观白话）",
        "target_diagram": "L2_02_workspace_and_coding.excalidraw",
        "target_label": "查看该分支图 →"
      }
    ]
  },
  "diagram_briefs": {
    "L1_01_recevo_system.excalidraw": {
      "layer_role": "L1 · 系统全貌",
      "takeaway": "本层 1 句话结论。",
      "points": [
        {
          "step": "② 准备目录并改代码",
          "before": "改前是什么做法",
          "after": "改后变成什么做法（不复读图上文字）",
          "example": "用具体文件名或数字举例"
        }
      ]
    }
  },
  "kpis": [
    {"label": "单元测试", "before": "10/10 通过", "after": "29/29 通过 (0.21s)", "badge": "旧测试零改动"}
  ],
  "artifact_comparisons": [
    {
      "title": "派生试验目录内容对比（trials/E0002/）",
      "subtitle": "只拷清单里的源码，隔绝父目录权重与日志",
      "before_label": "改前（单文件模式）",
      "after_label": "改后（多文件白名单）",
      "before_text": "trials/E0002/\n  └── model.py",
      "after_text": "trials/E0002/\n  ├── train.py\n  ├── predict.py\n  └── progress.jsonl"
    }
  ],
  "data_snapshots": {
    "ws_dir": "仅在折叠的逐节点原始 Diff 里需要补充具象数字样例时填写（不要复读节点卡片文字）。"
  }
}
```

---

## 五、审阅顺序建议

1. **顶部「结论总览」**：先读 1 句话总结论与 2–4 个按问题/方案分好组的卡片；
2. **中区「从属树切换 + 逻辑图」**：从 `L1` 全局出发，顺着 `L1 → L2 → L3` 切换查看结构变化（支持 `叠加 Diff` / `左右对照`）；
3. **图下「按流程顺序的精简对照表」**：按从先到后顺序看懂每步“改前 → 改后 + 具体例子”；需要逐行核对某个节点改写时，再点图上节点自动展开底部的「逐节点原始 Diff」。
