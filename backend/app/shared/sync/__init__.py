"""sync 域（B7-β 样板域）：变更流 + 推送幂等 + 乐观锁 + 冲突留存（ADR-004）。

边界：models 仍留 app/db/models/sync.py；本包为跨上下文能力，不反向依赖业务域 service 之外的内部实现。
"""
