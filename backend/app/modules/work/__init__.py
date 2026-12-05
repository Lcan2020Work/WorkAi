"""work 上下文（B7-β 样板域）：任务执行域——service（业务规则）+ task_repo（数据访问）+ schemas（契约）。

边界：models 仍留 app/db/models/work.py；跨域只调本包 service 或读本包 schemas 投影。
"""
