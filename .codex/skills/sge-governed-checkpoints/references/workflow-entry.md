# 统一执行入口操作说明

入口把既有任务定义、lane card、Context、admission、现态和审查工具串起来。它不新增任务 authority，不生成批准，不认证宿主 reviewer 身份，不替代 Stop Gate。

## 已采用合同的交付与恢复

新路径的采用依据是调用方独立固定的项目 policy 路径和原字节摘要。先由项目确定当前采用权限、producer、允许的 reviewer 和裁决原件路径、准确的合同原字节摘要及获准检查脚本的原字节摘要。合同与授权相互校验。现有包或 legacy mode 继续使用下节的原操作。

```bash
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py delivery \
  --repo /absolute/project --contract governance/delivery.json \
  --authority governance/project-policy.json --expected-authority-sha256 "$PROJECT_POLICY_SHA256" \
  --operation prepare --event-key E01
```

`prepare` 运行全部声明案例并把候选、实际运行和必要原件写入一个索引。合同的索引父目录须已存在。受影响原件从已验证存储读取，当前工作文件不能补位。 `resume` 只读，报告未运行、无变化、观察到影响、扩大基线或当前执行失败。 `revise` 带新 `--event-key`，使用原件与实际路径差异选择检查及所有下游。检查失败保存真实输出和状态，修正后用新事件复验。旧候选仍能明确回放。普通前置拒绝不运行检查或改变持久文件；若实际执行期间发现输入竞态，返回 `EXECUTION_INPUT_RACE` 和已尝试检查清单，当前索引不会提交争议绑定。调用方核清实际输入与任何命令副作用后重试。

`review` 和 `close` 均需 `--review`、`--expected-review-sha256`。这些值由持有独立原件与来源证据的角色提供。 `close` 同时需 `--event-key`。部分、失败和有界例外可登记，关闭需要当前合格检查和独立通过。 `project` 只读重算关闭及其当前原件。 `replay` 只读，带历史 `--event-key` 和调用方独立查证的 `--expected-candidate-sha256`，`--expected-authority-sha256` 这时使用调用方固定的当时授权摘要。可用 `--response-detail full` 查看各项历史身份，默认只返回摘要。历史权限无法用于当前写入。

可查 [交付实现](../scripts/workflow_delivery.py)、[合同 schema](../schemas/workflow_delivery_v1.schema.json)、[授权 schema](../schemas/workflow_delivery_policy_v1.schema.json)、[证据索引 schema](../schemas/workflow_delivery_evidence_v1.schema.json) 和 [独立裁决 schema](../schemas/workflow_delivery_review_v1.schema.json)。检查使用受 policy 固定的 Python 脚本与显式 argv/cwd，约定为只读，调用方须核对实际依赖闭包和副作用。该入口消费受信调用方提供的 pin。宿主身份、受信角色与独立来源归属仍须按现行角色和外部证据确认。涉及批准、安装、部署、产品验收或 Goal 关闭时继续使用相应现行门。

## 已采用任务的增量知识检查

在现有 `delivery` 合同的 `artifacts` 里增加 `artifact_id: "sge:kb-delta-scope"` 和 `role: "contract"`，由调用方固定的项目 policy 增加 `kb_delta`。范围原件提供 Git 基线和初判影响域。影响域可以为空，实际差异仍会纳入。项目需要完整提交时省略 `workspace_paths`，项目需要有界工作树时明确列出正式 KB 和相关变更的路径，并让可信 intake 使用相同范围。未申报的工作树变化会阻断。将交付控制文件存放在单独目录，其原件与其他证据分别固定。旧合同无采用信号时按原流程运行。

`kb_delta` 固定 `version: "1.0"`、`scope_sha256`、`entrypoint`、`result_schema`、`dependencies` 和 `render_check`。入口和所有校验脚本或 schema 依赖使用已解析的绝对路径与原字节 SHA-256。KB Builder 1.0 的四份 schema 均必须固定，其中结果 schema 单独列出。项目只读渲染命令以绝对解释器及已固定的渲染脚本起头，最后追加项目所需检查参数。调用方审查命令和依赖为只读，并在每个受支持的发布版本下验证。现场解析依赖漂移或缺失会阻断。

`prepare` / `revise` 绑定基线、实际 Git 候选、涉及路径与初判。`kb-check` 用当前候选运行真实 KB Builder，把完整结果和应由独立 reviewer 校验的 `kb_delta_sha256` 写到标准输出。传给预览和关闭的候选输入原件包含 `record`、`intake` 和 `review` 的绝对路径和原字节摘要，引入该原件的摘要由调用方按交接独立固定。

```bash
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py delivery \
  --repo /absolute/project --contract governance/delivery.json \
  --authority governance/project-policy.json --expected-authority-sha256 "$PROJECT_POLICY_SHA256" \
  --operation kb-check --kb-delta-input /absolute/independently-bound-input.json \
  --expected-kb-delta-input-sha256 "$KB_INPUT_SHA256"
```

SGE 独立 reviewer 在既有交付裁决加 `kb_delta_sha256`。随后 `close` 加入与预览相同的两个 KB 参数，重算并按审阅摘要绑定当前结果。真实结果 `complete`（必需处置均已完备）或 `no_update`（证据支持无需更新）才允许继续关闭。受阻结果保留 KB Builder 原诊断。关闭重试及只读 `project` 会重新检查现态，历史 `replay` 保留原有历史含义。生成索引和裁决不能进入采用任务的工作树快照范围。各知识原件、候选库、工具原件与项目校验依赖需要能回读，以便重算现态。

若 Goal 的受信完成谓词需使用实时知识关闭，增加 `fact=kb_disposition`、`operator=delivery_projection_current` 原子，在 `delivery` 固定 `repo`、`contract`、`authority`、`authority_sha256`、`task_id`。其中项目根须落在 Stop Gate 的 `--allowed-root` 内，合同与 policy 定位相对项目根。将 `project` 的完整 JSON 输出作为唯一的 `kb_delivery_result` 证据绑定到状态。Stop Gate 从受信谓词发起只读重算，并检查当前裁决、关闭与 KB 结果。

[范围格式](../schemas/sge_kb_delta_scope_v1.schema.json) · [候选输入格式](../schemas/sge_kb_delta_input_v1.schema.json)

## 旧执行包的日常使用

准备或委派新 lane 时先从现有任务合同选 JSON Pointer，制作一次 `workflow_spec_v1` 引用配置，运行 `scripts/workflow_entry.py prepare`。默认 reference_first，返回 canonical 包入口；派发时调用 render 获取原 renderer 正文，默认不持久化 prompt。恢复时运行 resume，按当前来源、finding、层级、快照和依赖决定下一动作。实变后使用新基线，不覆盖历史包。

```bash
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py prepare --repo /absolute/project --spec task/spec.json --out task/package
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py render --repo /absolute/project --bundle task/package
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py replay --repo /absolute/project --bundle task/package
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py check --repo /absolute/project --bundle task/package
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py run --repo /absolute/project --bundle task/package --command focused --checkpoint pre_validation --action check --target task-id
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py resume --repo /absolute/project --bundle task/package
```

`--repo` 必须绝对，其余路径与命令 cwd 必须相对该根；从任何调用目录都相同。API 为 `execute(request: dict) -> dict`，操作和 CLI 同名。`pass` 只表示该入口操作成功，`blocked` 携带稳定 fingerprint；CLI 分别返回 0/非零。

## 引用配置

`schemas/workflow_spec_v1.schema.json` 描述输入。`task_source={path,pointer}` 指向既有任务对象：task_id/session_id/acceptance_criteria_ids/write_scope/required_outputs/maximum_claim。它不是在 manifest 新建一份批准。card_template、context、topology 指向对应旧格式文件；写命令另需既有 approved admission。

`bindings=[{path,serialization,role}]` 使用 `raw_bytes` 或规范化 `canonical_json`；JSON 排版变化只对后者无影响。role=background 才允许无关追加；相关合同、源码、Goal、治理和拓扑必须绑定。工具自动绑定 task_source、card 所有引用、Context 本地存在且适用的 Required Reads、admission 全部引用和命令中的本地脚本，不能靠漏填 bindings 运行陈旧源码。外部阅读索引仍需人工依 Context 读取，不作为工具已经读懂的证据。

`commands` 为名称映射，字段为 argv 数组、cwd、action、target、checkpoint、mutating。`{python}` 替换当前解释器；shell=False，无 shell 插值。合法组合只有 check/false 或 builder、install、upgrade、release、deploy/true。只读声明仍由配置作者及独立审查负责，不是自动副作用检测。写动作运行前重新消费 `scripts/execution_admission.py`。

prepare 使用 `scripts/lane_task_card.py` 原 validator 与 `scripts/context_bootstrap.py` 原 validator；stage 完整封包后原子发布。默认v2包含原始 spec/card、manifest、seal及必要原件。每ref的 path 是精确逻辑来源路径，source=@path 是唯一合法行内指针，必须解析为同记录 path；use=bind 表示按该ref.role绑定来源。缺path/source/use/role/raw摘要、未知指针或错用途拒绝；manifest.lane_role严格等于冻结card.role。typed摘要与raw_sha256同时保留，不能混用。

workflow_spec_v1本身没有自由文本用途字段：binding用途由role区分，lane的实际工作由冻结card.role/lane/execution_command保留，history的background/dependency用途保留在冻结spec。相同字节在不同lane保留不同manifest/card，同一路径的不同显式binding角色也保留多条引用。use=bind只编码这项绑定关系，不推断人类业务用途、所有权或独立评审有效性；如来源未提供这些含义，不能凭字段存在宣称用途语义完整。

`prepare --base-bundle task/previous` 允许共享已冻结大实体，较小实体保持local。storage_ref={bundle,path}只能指向repo内供给包已验证原件，整个供给seal及引用图重算；绝对/../symlink逃逸、缺件、raw/typed/seal漂移、循环拒绝，不fallback live。供给闭包必须保留。同task/同完整输入异out也返回原canonical包，不建alias或新registry。相同输入保持字节不变，冲突不覆盖。显式 `--evidence-mode full_evidence` 保留原v1完整inputs/prompt与旧语义；旧v1包可只读check/resume/replay，不迁移改seal。

render实际调用原renderer并重查当前绑定；replay只读固定local/storage_ref，返回reference_count及按(path,role)排序的[{path,role,raw_sha256}]规范JSON摘要。live源码/台账更新不替换历史字节；历史可回放不等于当前run授权。并发忙返回 PREPARE_BUSY。崩溃残留stage/lock不可派发；操作者先确认无活跃prepare并保留证据，再清理锁。seal不提供签名或宿主身份认证。

## 现态恢复与来源支持

本次任务使用 state_sources 指向既有 task-bound 状态：findings/work_units/review_budget 为 `{path,pointer,expected_task_id}`，每次 resume 重读；snapshot 含 baseline/current 两 ref 和 delta_read_set。baseline 自动冻结，current 重读。源根对象 task_id 必须匹配当前任务；缺失或身份错配为 unknown，不回退 spec 旧数组，不释放任何 ready 工作。旧静态包兼容嵌入 findings/work_units/review_budget。

快照使用 `scripts/context_state.py` 的 compare_snapshots，非空结果原样传出。预算使用 `scripts/review_budget_preflight.py` 的 evaluate_budget；不能证明caller提供完整宿主历史。v2默认resume仍全部重算，只输出动作摘要：省略的空数组/状态映射/观察表示空；layers省略表示四层全部unknown，不能解读为通过；初始caller-only预算以unknown_host_history显示，不能作为准入。异常和非空来源观测保留，缺源明确ready为空。`resume --response-detail full` 返回原完整计算字段；v1仍返回原详表。Stop Gate可作为预声明命令调用 `scripts/stop_gate.py`，固定authority-root和摘要仍由调用方提供。

finding 保留 assertion、精确 source 行段/quote、observation、impact、producer 与 confirmation_ref。`closed` 是原来源生命周期，保持关闭且不列 confirmed_blocker；pending/needs_evidence/needs_review/unsupported/confirmed 是当前支持判断。行段匹配只证明定位；只有绑定断言/来源摘要且 reviewer 不等于 producer 的已有 supported 记录才列 confirmed_blocker，语义正确性及真实独立性仍由独立 lane 检查。C44 一类本地确认形状不证明业务断言。

reviews 指向已有独立结论索引：task_id/layer/verdict/reviewer/producer/round/bindings。四层 design/implementation/integration/independent_validation 独立显示 unknown/valid/stale。bindings 当前摘要不符则 stale，保留 round 并要求 rebaseline；不从代码文件存在倒推通过。

work_units 保留 id、ac_ids、depends_on、releases_dependency、observable_result、state、evidence。done 必须当前证据存在且类型化摘要匹配才能释放后继；这仍不是用户 AC 独立验收。连续两个 no_progress 且无新证据时要求 diagnose_no_progress，不擅自缩小目标或暂停。resume 不自动派发新 lane、不重置审查预算、不写回源状态。

## 结果与边界

run 的 argv/stdout/stderr/returncode/checkpoint/action/target 收据写在包外新路径；命令失败即返回 blocked，不串行继续下一命令。resume 的 pass 表示恢复计算成功；还要看 runnable 和 unknown/stale/next_action。没有宿主 hook 时，仅保证入口内检查，不能保证 Agent 无法绕开入口。完整独立审查、KB/Dashboard 收口和 Stop Gate 保持原职责。

## 文件状态预检与隔离恢复

`scripts/artifact_retention.py`由入口调用。preflight是独立只读操作，不塞入每个prepare：

```bash
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py preflight --repo /absolute/project --affected-path ignored.tmp --affected-path absent.txt
python3 .codex/skills/sge-governed-checkpoints/scripts/workflow_entry.py restore --repo /absolute/project --snapshot-json /absolute/state.json --target /absolute/empty-isolated-target
```

API `execute({repo,op:'preflight',affected_paths,declared_inventory?,declared_diffs?,declared_snapshot?,explicit_inventory?})` 返回snapshot。Git全集为HEAD、index各stage、worktree、untracked、显式affected ignored/absent，保留原路径及path_base64、exists/type/mode/raw字节；rename旧新路径都保留。diffs.cached/unstaged保留完整binary patch与全部hunks，申报集合任一差异即拒绝。不按空格split、不归一化Unicode；原生FS不能区分NFC/NFD的支必须保留environment error。无Git须显式inventory，只支持complete_diff=false，不能证明完整diff。调用方必须申报受影响ignored；不收集所有无关忽略内容。

restore的snapshot参数为preflight结果内的snapshot对象；CLI --snapshot-json也读取这个对象。只允许源仓外的空目标，从原始内容经Git plumbing重建HEAD文件树/index/worktree并完整read-back核对，absent仍不存在；不复制.git/index、不修改源仓。目标commit身份不等于源commit，不保证ACL/扩展属性或LFS/submodule外部实体；不支持的Git/type明确拒绝。Git源读取关闭optional locks，不刷新用户index。

restore单独写目标Git对象/index、权限和symlink，不在默认prepare/check/resume/render/replay有限计量闭包内；默认操作不会隐式触达该分支。恢复成本未计量时保持not_measured，不能把默认有限独立审计泛化为整个helper只读或所有成本已知。完整操作者实任务交付仍须相应Session独立冻结与验收。
