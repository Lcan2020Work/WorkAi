# 迭代纪要模板（复制为 `Mx.md` 或 `Mx-<子项>.md`）

> 需求 16 的落地：**收工必写**。哪怕这一轮只做了一半，也要留下「做到哪、卡在哪、下一步是什么」。
> 命名：`docs/iterations/M0-A.md`、`M1.md`、`M5-hotfix-001.md`。

| 项 | 值 |
| --- | --- |
| 里程碑 / 子项 | M_ · ____ |
| 时间 | YYYY-MM-DD（区间） |
| 覆盖需求编号 | 1、13、…（必须能在 [REQUIREMENTS.md](../00-CHARTER/REQUIREMENTS.md) 找到） |
| 相关文档 | [SYSTEM.md] / [ADR-0xx] / [DOMAIN-MODEL.md] / [MILESTONES.md] |
| 结论 | ✅ 达成 / 🟡 部分（说明） / ❌ 未达成（说明卡点） |

## 一、目标（开工时写，收工时对照）

- 可验证的目标，一条一个动作，不写「优化体验」这类形容词。

## 二、本轮做了什么

按「模块 → 关键文件 → 为什么这么改」列，不贴大段代码。

## 三、实跑结果 / 验收证据

```
命令                                  结果
alembic upgrade head                  ✅
scripts/check_db.py                   ✅
scripts/smoke_api.py                  ✅ N passed / 0 failed
npm run type-check && npm run build   ✅
```

- 对照 [MILESTONES.md](../20-PLANNING/MILESTONES.md) 的本里程碑验收口径，逐条打勾或写明未达成原因。

## 四、发现并修复的缺陷

| ID | 现象 | 根因 | 修复 | 是否登记进技术债台账 |
| --- | --- | --- | --- | --- |
| TD-0x | | | | ✅ 已更新 [SYSTEM.md §七](../10-ARCHITECTURE/SYSTEM.md) |

## 五、做了哪些决策（没有就写「无」）

- 新增/推翻 ADR：`ADR-0xx`（**旧编号不改**，推翻写 `Supersedes ADR-0yy`）→ 同步 [ADR.md](../10-ARCHITECTURE/ADR.md)。

## 六、踩坑与环境注意

（版本、编码、代理、脚本、IDE 等，写给下一次开工的人，含未来的自己。）

## 七、遗留与下一步

- 本里程碑内遗留：
- 交给下一里程碑：
- 需要用户拍板：

## 八、数据与发布动作

- [ ] `CHANGELOG.md` 已更新
- [ ] 版本号四处同步（见 [RELEASE.md](../RELEASE.md)）
- [ ] 打 tag：`vX.Y.Z`
- [ ] 备份：本轮如涉及迁移，迁移前库文件已另存（`.preMx.bak`）
- [ ] 技术债台账已刷新，新债已编号
