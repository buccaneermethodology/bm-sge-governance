# 统一执行入口与现态恢复合同

_Owner: SGE governance | Version: 1.2.0 | Status: active | Updated: 2026-12-05_

## 界面与权威

- workflow_entry.py 统一协调治理交付和旧执行包。项目明示采用 workflow_delivery_v1 时，日常交付用 delivery；旧 prepare/check/run/resume/render/replay/preflight/restore 和 full_evidence 保持原接口。安装或发现配置时不自动采用。
- 所有路径以显式绝对 repo 为根，其他路径相对且解析 symlink 后不得越界。任务对象和 card 的身份、Session、AC、写域、输出、声明上限逐项比较；历史 dependency/background 引用不替换当前身份。

## 明确采用后的最小交付

- 交付合同保存预期、输入和检查关系、完成谓词；单一证据索引保存实际原件身份、运行和当前或历史事件；外部独立裁决原件提供实际 verdict。提示、导航、检查列表和关闭阅读面按需派生。工具只写合同明确的索引，批准和宿主 reviewer 身份由调用方从受信来源核验。
- 调用方从项目授权来源独立固定当前 policy 的逻辑路径和原字节 SHA-256。该 policy 约束 task、producer、reviewer 来源、合同 raw 摘要和已审检查脚本。合同的采用声明和精确 raw 摘要须双向相符。旧模式或缺采用许可继续走旧入口。需要执行准入、独立验收或 Stop Gate 的动作仍各消费原门禁。
- 先比较实际 raw、typed 和路径身份，再按声明且经检查的直接输入与案例依赖计算传递闭包。纯阅读变化复验对应阅读检查并复用未受影响的合格证据。阅读文件参与行为依赖时，按实际行为闭包复验。合同、权限、oracle、执行依赖、未登记变化或影响未知要求扩大基线或阻断。无变化查询和重试不落地副本、包或新事件。
- 复验失败保留已执行命令的真实输出与退出码。当前候选进入 execution_failed，失败及其未运行的下游不进入有效运行集合；可用原始双锚回放过去的修订。修正后用不同事件重新运行受影响和之前未合格的案例。前置拒绝与执行后失败均有明确返回。
- 回放消费调用方单独固定的历史候选与当时授权摘要。回放重算事件、两个历史原件、输入和运行身份；当前同名原件不能替代历史保全。关闭基于当前可重算运行和外部独立裁决，其原件、任务、候选、运行和案例均须绑定。部分、失败及有界例外可登记且不关闭；关闭阅读面按需重算，项目层最终机制及 Stop Gate 保持原责。

## 采用任务的增量知识检查

- 项目经受信 policy 明确采用后，固定增量知识范围原件、Git 基线、初判影响域和已发布版本的 KB Builder 入口及依赖。准备及修订绑定实际 Git 差异与候选身份；工作树有界模式要求固定范围覆盖正式 KB 与实际相关差异。不采用的交付任务保持原判据。
- 当前知识是否必需更新使用真实 KB Builder 的版本化检查与独立复核。即使初判为空，必需知识的缺失、过期、待证或待授权均会阻断。经证据支持的纯编辑和仅执行信息可返回无需更新。允许延期仍需要既有范围权威，类型或校验退出不能提供批准。
- 正常交付关闭重跑同候选的检查，在现有独立交付裁决绑定适用的版本、输入、实际结果和差异之后写入既有证据索引。只读预览、同键关闭重试和现态投影均重新检查。历史回放保持原来语义，不能用过去的通过结果取得当前关闭。
- 受信完成谓词明确要求实时交付投影时，Stop Gate 按固定项目、合同、policy 和任务重算，验证同一关闭和独立裁决。此门禁覆盖已采用的执行入口，语义与来源归属由相应独立角色复核。

## 冻结与失效

- raw_bytes 为原字节 SHA-256；canonical_json 使用 UTF-8、ensure_ascii=False、sort_keys=True、separators=(逗号,冒号)。v1 card 保持旧 canonical 摘要；v2 每ref另存 raw_sha256，typed 等价不能替代历史原字节。
- prepare 默认 reference_first，校验旧 card/Context 后原子发布 workflow_manifest_v2。相同任务/完整输入异out返回已存在canonical包，不创建alias或新台账；已有out冲突拒绝。显式 full_evidence 保留原v1 inputs/prompt/manifest语义；旧包只读，不迁移。
- 每个v2 ref保留path、role、source、use、typed digest与raw_sha256。source=@path是唯一合法行内指针，严格解析为该ref的原始逻辑path；use=bind表示按role绑定该来源。manifest.lane_role必须等于实际冻结card.role，缺失、非法指针、用途错配、串task都拒绝。
- base_bundle仅复用已验证原件；较小实体保留本地，大实体可用storage_ref={bundle,path}指向repo内固定供给包实体。供给seal、整引用图、typed/raw均重算；绝对/../越界、缺件、原件或seal漂移、循环拒绝，不回退live。供给闭包须随消费者保留，不自动清理。seal不是签名或宿主身份认证。
- render按原renderer实际生成提示而默认不落prompt；不跳过当前绑定校验。replay只读固定local/storage_ref，不读取live原件，返回按(path,role)排序的[{path,role,raw_sha256}]规范JSON摘要；历史有效不提供当次写权限。
- workflow_spec_v1无自由文本用途字段。binding以role区分，lane实际工作由冻结card.role/lane/execution_command保留，history purpose由冻结spec保留；同一路径不同显式binding角色保留多记录，同字节跨lane保留独立引用。use=bind只表示绑定关系，不推断未提供的业务用途、所有权或独立review有效性。

## 执行与恢复

- 命令只接受预声明 argv/cwd/checkpoint/action/target。check/false 不消费写准入；builder/install/upgrade/release/deploy 必须 true 且运行前消费旧 admission。命令只读性由配置作者及独立审查负责，不作任意程序副作用静态分析。
- state_sources 引用既有 task-bound findings/work_units/review_budget 和 snapshot baseline/current，不新增手工平行账本。baseline 冻结，其余现态每次 resume 重读并记录 observation。缺失/类型/身份错配为 unknown，不回退嵌入静态数组，ready 工作清空。
- 旧 context_state.compare_snapshots 结果原样传播；review_budget_preflight.evaluate_budget 保留原 lineage/events；缺源先 inspect_state_sources，stale 或 rebaseline_required 要求 rebaseline；连续两个无贡献单元要求诊断，不自动暂停。
- v2 resume默认摘要仍执行全部现态、独立层、预算、快照和依赖重算。空数组/空状态映射/空观察省略即空；layers省略即四层全部unknown，不代表通过；初始caller-only预算显示unknown_host_history，不是准入。异常观察和非空状态保留，缺源明确ready为空；response_detail=full按需返回原完整计算结果。v1仍返回原详表。

## 支持判断与生命周期

- finding 精确行段和 quote 只证明定位；assertion/observation/impact 与独立 confirmation 绑定才可列 confirmed_blocker。宿主身份与原文语义仍由独立 Reviewer 确认。
- closed 是既有 finding 来源生命周期，投影保留 closed 且 confirmed_blocker=false；支持判断 pending/needs_evidence/needs_review/unsupported/confirmed 不得覆盖关闭生命周期。
- design/implementation/integration/independent_validation 分层 unknown/valid/stale，文件存在不推通过。done 工作需当前证据类型化摘要匹配才能释放依赖，仍不替代原 AC 独立验收。

## 声明与部署边界

- API 或 CLI pass 仅证明该操作范围成功；自测不等于独立验收，机制验收不等于产品试点或完整 Goal 完成。无宿主 hook 只承诺入口内。
- 默认 Skill 准备/委派/恢复路径引用操作说明。公共发布 exact allowlist 含入口、schemas、reference 和全部旧工具依赖，临时安装副本实际运行四命令后才能声明安装可用；不因此宣称发布或生产适用。

## 文件状态预检与隔离恢复

- preflight是独立只读操作，不隐式嵌入每个prepare。Git使用NUL路径集合及HEAD/index/worktree三层原始字节、类型、mode、existence、untracked、显式受影响ignored、rename旧新路径；cached/unstaged各存完整binary diff及全部hunk。declared_inventory/declared_diffs/declared_snapshot任一不等即拒绝。显式affected_paths须含受影响ignored与absent；普通Git枚举不会覆盖未申报ignored。
- 无Git必须给explicit_inventory，并只声明complete_diff=false、explicit_inventory_only，不能从unknown证明完整差异。Unicode/NBSP不strip或归一化；原生FS无法区分NFC/NFD时该支是environment error而非PASS。特殊Git模式、目录型替换等不支持类型明确拒绝，不冒称可恢复。
- restore是独立可写操作，输入精确snapshot，只允许源仓外空目标，拒绝与源仓祖先/后代重合及非空目标。使用隔离目标Git plumbing重建HEAD文件树、index各stage、worktree原件及absent，重新preflight全量比较三层与diff；不复制.git/index，不覆写用户源仓。它恢复的是可观察文件状态，不保留原commit身份、ACL、扩展属性或外部LFS/submodule实体。
- prepare/check/resume/render/replay不调用restore，也不触达目标Git写分支。restore的chmod/symlink/Git对象和index写入单独列副作用，其成本不属于默认三组有限Meter闭包，未实测时保持not_measured；独立写覆盖审计只覆盖实际固定事件可达写域，不得据此宣称整个helper只读或全域成本已知。

## Source Scope

- `统`
- `一`
- `执`
- `行`
- `入`
- `口`
- `的`
- `输`
- `入`
- `绑`
- `定`
- `、`
- `现`
- `态`
- `适`
- `配`
- `与`
- `声`
- `明`
- `边`
- `界`
