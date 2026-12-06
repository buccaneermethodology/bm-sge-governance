# Strategy KB Promotion and Source Policy

_Owner: sge-kb-governance | Version: v1.2 | Status: active | Updated: 2026-11-25_

## Authority Ladder

| 层 | Carrier | Authority |
| --- | --- | --- |
| L1 | 用户原始意图与批准 | 任务和 scope authority |
| L2 | kb/data machine-readable contract | 稳定 canonical truth |
| L3 | 由 canonical JSON 生成的 kb/docs | 阅读面，不可独立编辑 |
| L4 | Dashboard 与 closeout | 执行状态、决定、阻断和 evidence |
| L5 | tests/runtime/reports | 与 claim 匹配的观察证据 |
| L6 | 派生索引与可视化 | 只读 projection |

## Promotion Criteria

- [ ] 规则跨 Session 稳定，而非单次 workaround。
- [ ] 规则可复用且能与来源产品事实分离。
- [ ] owner、authority、dependencies、non-goals 与 claim ceiling 明确。
- [ ] 存在 canonical JSON 或新的 frozen contract，而不是只引用 Markdown。
- [ ] 独立 Validation/Semantic Review 已检查 truth placement 和误用风险。

## Contract Delta Scan

| 分类 | 落点 |
| --- | --- |
| promote-to-KB | 稳定规则进入 kb/data，并重新渲染阅读面 |
| Dashboard-only | 执行状态、blocker、decision、candidate next session |
| gate-docs later | 尚未冻结的操作说明 |
| runtime/tests later | 需要单独合同和验收的行为变化 |
| deferred session | 当前 scope 外但具体可执行的 follow-on |

## Source Policy

- 来源阅读面只用于理解；promotion 必须追溯 canonical source 或显式记录 null reason。
- 外部/历史来源使用逻辑 provenance 和固定 revision，不把本机绝对路径写入公共 canonical truth。
- Dashboard inventory、schema-valid、render pass 和派生 projection 都不能替代 semantic promotion。

## 明确非承诺

- 不 wholesale promotion 来源目录。
- 不把 report、derived projection、closeout 或 runtime output 当 semantic law。
- 不因 KB promotion 自动改变 runtime、schema、acceptance 或发布状态。

## Claim Ceiling

本策略只规定 canonical truth、execution memory 和 derived projection 的 promotion/source 边界；不证明任何具体 artifact 已 promotion、发布或生产就绪。

## 来源固定与正常知识库维护示例

本例补充现有Source Policy和Promotion Criteria的操作说明。维护对象是本策略的canonical JSON及由它生成的reader：先固定解释所依据的原件，再只修改canonical JSON，用既有renderer生成阅读面，最后交独立审查。它不增加promotion条件，也不替代用户批准、独立裁决或当前执行准入。

逻辑来源包括AGENTS.md、kb/data/strategy/strategy_human_ai_development.json、kb/data/strategy/strategy_semantic_surface_engineering.json及.codex/skills/sge-governed-checkpoints/references/workflow-entry.md。实际任务把来源的逻辑路径、固定revision或原始字节摘要、本地原件位置、role和serialization记录在任务自己的SourceMap中；公开canonical只保留可移植说明，具体私有批准、任务包和review入口留在执行记忆。

1. 确定真实维护结果和范围。任务合同、lane card与Context必须使用同一task_id/session、AC、write_scope、required_outputs及maximum_claim；只写已授权canonical JSON与对应reader。先读取来源原件，确认既有规则与本次解释的关系，不把reader、report或schema-valid升级为稳定语义规则。
1. 固定原件。对Git中已有来源用明确revision取回当时字节；对未提交候选保全实际raw字节与类型/mode，登记逻辑来源和SHA-256，不把当前HEAD冒称包含候选。原件必须可恢复，不能只记录一个可变路径或摘要。下面source-v1.raw是任务自有原件，不进入公共KB。
1. 在canonical JSON修改已授权的解释，保留原有authority、promotion与non-promises；从现有kb/render_manifest_v1.json选出该文档唯一条目，形成任务本地单文档manifest，正常调用renderer并以--check核对。reader仅由renderer生成，不手工编辑；render通过只证明投影一致，不证明semantic promotion。
1. 用workflow_spec_v1绑定实际任务合同、card、Context/topology、来源原件、canonical JSON、生成reader及任务Current记录；Current除state_sources外也作为source绑定。commands提供合法非空只读check声明，路径均在consumer内解析。若需要写命令，另按现行规则消费对应action/target的fresh admission。
1. 在实际使用的安装Skill执行prepare→render→check→resume→replay，保全每条命令的argv/cwd/工具身份/时间/rc/raw输出。prepare返回canonical包入口；无实变或新增留证义务的同输入异out重试应返回既有入口，不制造新包。render返回按需提示，check核现态绑定，resume需继续查看runnable、unknown/stale及next_action，不能仅凭pass放行。
1. 交独立审查者读取原始目标、来源固定映射、actual diff、canonical/reader及完整包供给闭包；其结论须覆盖实际版本，不能用Builder自检或replay成功代替独立通过。审查未结束时只称维护候选，原件可回放不授予当前写权限。

```bash
# 先将 PROJECT_ROOT、SOURCE_REV、SOURCE_PATH、TASK_DIR 设为当前真实任务值
# Git来源固定；未提交候选另保全实际raw字节，不用HEAD代替
git -C "$PROJECT_ROOT" show "$SOURCE_REV:$SOURCE_PATH" > "$TASK_DIR/source-v1.raw"
python3 -c 'import hashlib, pathlib, sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$TASK_DIR/source-v1.raw"
```

```bash
# RENDERER来自同一精确候选；单文档manifest由现有清单的对应条目抽取
python3 "$RENDERER" --data-dir "$PROJECT_ROOT/kb/data" --manifest "$TASK_DIR/RenderManifest.json"
python3 "$RENDERER" --data-dir "$PROJECT_ROOT/kb/data" --manifest "$TASK_DIR/RenderManifest.json" --check
```

```bash
# ENTRY为实际使用的Skill入口；SPEC、BUNDLE均相对PROJECT_ROOT，PROJECT_ROOT为绝对根
python3 "$ENTRY" prepare --repo "$PROJECT_ROOT" --spec "$SPEC" --out "$BUNDLE"
python3 "$ENTRY" render --repo "$PROJECT_ROOT" --bundle "$BUNDLE"
python3 "$ENTRY" check --repo "$PROJECT_ROOT" --bundle "$BUNDLE"
python3 "$ENTRY" resume --repo "$PROJECT_ROOT" --bundle "$BUNDLE"
python3 "$ENTRY" replay --repo "$PROJECT_ROOT" --bundle "$BUNDLE"
```

## 来源变化后的历史回放与失败处置示例

本节接续同一真实维护实例：首版已按既定流程完成独立审查后，来源或执行台账发生实质变化。先保留首版完整包及供给闭包，再更新当前canonical、reader和Current记录；旧结论只适用于其冻结版本。以下分支解释现有source-policy、authority与promotion边界，不增加规则，也不把历史pass当成当前执行权限。

1. 输入：首版独立review、其明确适用的KB原字节、SourceMap、seal/manifest和全部local/storage_ref供给实体。动作：在新版本写入前复制并核对旧闭包的raw摘要、类型与mode，记录真实review完成时间及新版本开始时间；沿同工件lineage累计审查预算，不能通过改名、换包或换reviewer重新计数。观察：旧包每个引用都能从固定原件取回；任一缺件或摘要不符就停止依赖该包，按现行规则重建或重核，不从当前同名文件偷偷补件。
1. 输入：已保全旧包与真实更新后的canonical/reader及任务Current记录。动作：先用旧包replay读取首版raw，再用同旧包check当前状态。观察：replay成功应与首版raw集合相同；check应以BINDING_DRIFT等明确失败识别当前绑定变化。若replay也失败，应检查旧供给闭包完整性；若check仍pass，应核对是否漏绑实际KB或Current，不把它解释为新版本已通过。
1. 输入：新来源固定原件、实质修订内容及同一task_id的新revision/spec/card/Context。动作：按现有条件决定delta或rebaseline，新spec绑定当前canonical/reader/Current和本版Context，合法非空commands也指向本版；可用--base-bundle共享仍完整且未变的旧实体，不覆盖旧seal。观察：新prepare/render/check/resume/replay均有实际原输出；独立review覆盖新版本actual diff和实际终态之前只称候选。旧replay和新schema通过均不能替代该独立结论。
1. 来源不可取回分支的输入：待promotion内容及其origin logical path、固定revision、raw摘要和实际读取错误。动作：先尝试既定固定来源；无法恢复时在执行记忆中显式记录null reason、失败命令及缺失范围，保留已有可信原件，不把null或空文件当成功恢复。观察：只支持已取得来源所及的有限结论；若该缺失来源是promotion依据，停止该promotion并按现有规则重核。原规则允许显式null reason，不等于允许自动批准无依据的新规则。
1. 来源冲突分支的输入：两个互相矛盾的来源原文、各自revision/逻辑路径/authority和最新用户指示。动作：保全两个版本及冲突点，按现行authority ladder确定何者对当前任务有权威；涉及必须人类裁定的scope/批准时明确提交decision，未裁定前保持受影响项blocked或unknown。观察：旧独立结论仍只解释旧固定输入，不以时间更早的授权覆盖最新指示，不把Dashboard状态或reader投影当作canonical law。

```bash
# OLD_BUNDLE指已保全首版；来源和Current实变后执行，不能把check非零改写为成功
python3 "$ENTRY" replay --repo "$PROJECT_ROOT" --bundle "$OLD_BUNDLE"
python3 "$ENTRY" check --repo "$PROJECT_ROOT" --bundle "$OLD_BUNDLE"
# 核raw集合等于首版；现态check应报告BINDING_DRIFT并返回非零
```

```bash
# NEW_SPEC含本版Context、非空合法commands及实际变更来源；不覆盖OLD_BUNDLE
python3 "$ENTRY" prepare --repo "$PROJECT_ROOT" --spec "$NEW_SPEC" --out "$NEW_BUNDLE" --base-bundle "$OLD_BUNDLE"
python3 "$ENTRY" render --repo "$PROJECT_ROOT" --bundle "$NEW_BUNDLE"
python3 "$ENTRY" check --repo "$PROJECT_ROOT" --bundle "$NEW_BUNDLE"
python3 "$ENTRY" resume --repo "$PROJECT_ROOT" --bundle "$NEW_BUNDLE"
python3 "$ENTRY" replay --repo "$PROJECT_ROOT" --bundle "$NEW_BUNDLE"
```

```json
{
  "origin_logical_path": "logical/source/document",
  "fixed_revision": "the-recorded-revision",
  "retrieved_raw_sha256": null,
  "null_reason": "记录实际来源不可取回原因及失败证据入口；不是批准或来源恢复成功",
  "affected_claim": "受缺失来源影响的具体内容；保持未决，不自动promotion"
}
```

## Source Scope

- `AGENTS.md`
- `kb/data/strategy/strategy_human_ai_development.json`
- `kb/data/strategy/strategy_semantic_surface_engineering.json`
- `Dashboard/Artifacts/Stage-Plan-SP-001/SP001_S013_SourceAdjudication.md`

## Related Docs

- `sge-strategy-human-ai-development`
- `sge-strategy-semantic-surface-engineering`
