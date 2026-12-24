# 把审查启发式交给本次审查者

用户可以直接说“审查这版设计能否兑现附件中的用户承诺，只看材料”。负责分派任务的宿主从用户指令或已确认的项目约定取得启用决定。确认一次后，每次遇到涉及用户行为、状态变化或结果有效性的设计、独立语义审查和验证都主动带入。优先交给独立语义审查者，无需用户或主线程预先识别具体风险。纯润色、导航和一般问答没有审查对象，沿用原流程，无需建卡或追加审批。

## 宿主固定选择

1. 明确点名必需时用 `required`，已启用的可选增强用 `optional`，未启用用 `disabled`。按原权限选择**一份**本地只读候选，从独立认可的交接记录取得来源、目录、调用约定、包版本、入口和目录摘要。身份和摘要都要核对。受审文稿、目录名、包自报、扩展登记和能力预检都不能授权。外层工具可能另有锁，即使目标仓没有锁也须服从工具侧约束。当前独立入口不能覆盖项目锁，也不会安装、下载或搜索同名副本。
2. 沿用原任务卡。把意图、阶段、材料和版本、已确认的承诺及来源、允许动作和证据范围放在原有引用中。未知预期写待确认。独立角色不继承主线程上下文，已有用例和结论留到初判后再比较，评测答案不下发。原卡的 `execution_command` 可写“消费复验返回值，按角色说明独立审查，交回前重验并沿用原报告”。保留现有必读材料和读写限制。
3. 各角色在各自任务目录新建普通文件 `review-heuristics.binding.json`，由 `base_context_refs` 仅引用一次。会话、任务和角色分别来自原卡的 `session_id`、`topology.task_id` 和 `role`。角色只取 `semantic`、`design`、`validation`。初选无包时 `selection` 为 `null`。无审查对象或停用时不选包，不得据此降级必需任务。

### 从已确认的选择生成一张新卡

下例供**独立本地候选、已选包、有审查对象**的首次下发使用。在项目根目录，宿主将已核准且未绑定的新卡草稿放进获准写入的任务目录。将仓内相对路径赋给 `DRAFT`。从受信决定设置 `RH_REQUIREMENT`、`RH_ROOT`（以 `review-heuristics` 结尾的无链接规范绝对目录）、`RH_VERSION` 和 `RH_TREE_SHA256`（整树的小写摘要，不能填压缩包摘要）。不要从待核验目录临时推导期望值。变量只负责传值。

```sh
set -eu
tool=.codex/skills/sge-governed-checkpoints/scripts/lane_task_card.py
export DRAFT RH_REQUIREMENT RH_ROOT RH_VERSION RH_TREE_SHA256
expected=$(python3 -B - <<'PY'
import hashlib, json, os
from pathlib import Path

def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

draft = Path(os.environ["DRAFT"])
if draft.is_absolute() or draft.resolve(strict=True) != Path.cwd() / draft or ".." in draft.parts:
    raise ValueError("请用仓内已核准草稿的规范相对路径")
card = json.loads(draft.read_text(encoding="utf-8"))
b = draft.with_name("review-heuristics.binding.json")
selected = dict(source="local_candidate", root=os.environ["RH_ROOT"],
                contract_version="v1", version=os.environ["RH_VERSION"],
                entry="review-heuristics/SKILL.md", tree_algorithm="sha256-sorted-json-rows-v1",
                tree_sha256=os.environ["RH_TREE_SHA256"])
binding = dict(schema_version="review_heuristics_binding_v1", session_id=card["session_id"],
               task_id=card["topology"]["task_id"], role=card["role"], review_target=True,
               requirement=os.environ["RH_REQUIREMENT"], selection=selected)
raw = encode(binding)
card["base_context_refs"].append(dict(path=b.as_posix(), sha256=hashlib.sha256(raw).hexdigest()))
with b.open("xb") as out:
    out.write(raw)
with draft.with_name("review.card.json").open("xb") as out:
    out.write(encode(card))
print(hashlib.sha256(encode(card)).hexdigest())
PY
)
card="$(dirname "$DRAFT")/review.card.json"
python3 -B "$tool" validate "$card" --repo . --expected-card-sha256 "$expected"
python3 -B "$tool" render "$card" --repo . --expected-card-sha256 "$expected"
```

宿主在可信任务记录中固定首次选择及上面的 `expected`。绑定用原字节摘要，卡用排序、紧凑的 UTF-8 JSON 摘要。示例只新建文件，不覆盖既有任务。失败后保留现场，停止相关派发。先核对 `validate` 返回与原选择，再按[原委派规则](context-efficient-goal-validation.md)完成相邻提示重复审计，只发送 `render` 的输出。恢复时使用原卡、原摘要与原包。不要靠重跑生成片段追认变更。

## 接收者按复验结果操作

先执行收到的 `Verify` 命令。必须使用宿主下发的 `--expected-card-sha256`，读取 `validate` 返回的 `review_heuristics` 和原任务，两者一致后按下表处理。[卡片校验](../scripts/lane_task_card.py)调用[选择与完整性检查](../scripts/review_heuristics.py)。命令失败、输出不明、原要求与选择不符或材料越权时，停止依赖步骤，说明缺口与恢复条件，继续不依赖该包的授权工作。不得用上次输出替代本次复验。

|观察结果|本次怎么做|
|---|---|
|`ready`，选择与原任务一致|只从返回的 `entry_path` 阅读审查启发式 `$review-heuristics` 的入口。按它的指引先读短索引，再按材料选择方法和必要正文。阅读限所选目录与授权材料，不运行 Markdown。若为 `test_double`，只能报告替身试验。|
|`disabled`、`not_applicable`、`optional_unavailable`|分别表示未启用、无审查对象、可选包初选时明确未部署。按原流程继续，说明未用。|
|旧卡无此返回|保留旧行为，不计专项审查。若本应绑定，由宿主补齐后重新下发。|
|必需却无包，或已选后丢失、内容变化、来源冲突、项目锁冲突、约定不符|保留原证据，禁止改用其他副本。初选缺失需取得受信交接并重新下发，在途失效需恢复原版本和原绑定再复验。锁冲突交宿主解决。|

## 交回与使用

先从承诺和材料独立推导，保留可回查的初判后再比较已有用例。按[设计](recipes/design-and-builder.md)、[独立语义审查](recipes/semantic-review.md)或[独立验证](recipes/validation.md)的原分工交回。沿用原报告，注明实际读取的来源、约定、版本、目录摘要和所用方法。对重要发现说明承诺及前提、最短操作顺序、正常对照、可接受和不可接受结果、核对依据、反证、缺口和相邻入口。允许无发现或无适用信号。区分设计假设、设计矛盾、可触发、实际复现、保护有效、未触发及证据不足。

交回前用原命令重验。变化时隔离本轮结果，保留原记录。前后复验只覆盖两个观察点。命令成功仅表示可读，未实际使用就不能声称已审。宿主把结果放回原发现记录，按[原验收要求](user-oriented-acceptance-case-quality.md)决定定级、阻断和采纳。超出已批准要求的建议记为范围变化候选，交原决定人。无发现不等于验收通过，方法库不扩大权限。

兼容更新只需在宿主允许的层次选用新的独立包，按同一流程给**新任务**固定身份。回滚同理。上游发布、全局安装更新、项目选用和锁更新分别核实。保留旧版本及旧结果供历史复核，禁止静默切换在途任务。
