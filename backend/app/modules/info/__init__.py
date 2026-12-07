"""信息域上下文（M2-A）：captures / materials / events。

边界：models 在 app/db/models/{capture,knowledge,schedule}.py；跨域只调本包 service
或读本包 schemas 投影。**不在此 re-export 子模块**——uow 导入 repo 时若触发
本文件再导 service，service 又要导 uow，构成循环导入（与 work 包同款约定）。
"""