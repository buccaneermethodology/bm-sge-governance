# Delta Validation recipe

1. 读取上一轮 Validation State Snapshot；验证 baseline revision、tracked/untracked/renamed/generated inventory。
2. 只读取 changed files、受影响 gates、未关闭 blocker 与最终状态面。
3. 用户意图、Goal、治理、AC、授权、声明上限、真源、拓扑、威胁模型或 baseline 身份变化时重新建基线。inventory 的已登记差异可在原基线下精确判定，未登记路径、未知影响、缺少必要证据或受影响门不明时重新建基线。登记路径本身不提供安全结论。
4. 默认 initial validation → blocker-fix delta validation → final-state reconciliation；第四轮起记录 blocker admissibility 或 rebaseline reason。
5. 同一根因连续两轮新增 blocker 时升级 rebaseline、hardening Session 或人类 scope decision。
6. 只读窄 reconciliation 可单独 Validation lane；实现、KB truth、runtime/schema、acceptance 或 semantic widening 仍启用必要 lanes。
7. 局部 Delta Review 只读修改文件摘要、finding disposition、同类一致性结果和未变合同摘要确认；只有 authority、合同、事实、范围或证据身份变化等已声明 trigger 才 rebaseline。

已明确采用交付合同的项目用 `delivery resume` 观测差异，通过 `delivery revise` 运行实际影响的传递闭包。只影响纯阅读检查时，原行为证据按原运行 ID 续用。检查失败时记录实际失败并阻断下游。恢复须使用修正输入及新事件；旧结果可按原身份回放。具体操作见 [统一执行入口](../workflow-entry.md#已采用合同的交付与恢复)。

完整 snapshot/card/audit schema 扩读 `../context-efficient-goal-validation.md`。
