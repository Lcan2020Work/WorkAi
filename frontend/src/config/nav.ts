/**
 * 一级导航配置（需求 3、4 / FEATURE-MATRIX §一）。
 *
 * 侧栏与路由都由这份配置驱动：新增模块只改这里 + 注册一个视图，
 * 未落地的模块先挂占位页并标里程碑，避免「菜单里有、点了白屏」。
 */

export interface NavItem {
  to: string
  label: string
  icon: string
  /** 已可用（有真实视图）；false 时进占位页。 */
  ready?: boolean
  /** 未落地时属于哪个里程碑，占位页要写清楚，别让人以为已经能做。 */
  milestone?: string
  /** 该模块计划提供什么（占位页展示，也当作开发的验收清单）。 */
  planned?: string[]
  /**
   * 可见角色白名单（M4b-C）：登录形态按 `auth.session.user.role` 过滤；
   * 单机/未登录形态（无 role）一律隐藏——管理面在无登录态时本就不成立。
   * 后端仍以权限点为准（这里只是不摆出点了必 403 的菜单）。
   */
  roles?: string[]
  /** 不是路由而是动作：命令面板 / 生成报告 / 同步面板 / 退出登录。 */
  action?: 'palette' | 'report' | 'sync' | 'logout'
}

export interface NavSection {
  key: string
  label: string
  items: NavItem[]
}

export const NAV_SECTIONS: NavSection[] = [
  {
    key: 'work',
    label: '工作中心',
    items: [
      {
        to: '/overview',
        label: '工作总览',
        ready: true,
        icon: 'M4 5h7v7H4zM13 5h7v4h-7zM13 13h7v6h-7zM4 16h7v3H4z',
      },
      {
        to: '/tasks/today',
        label: '今日任务',
        ready: true,
        icon: 'M9 6h11M9 12h11M9 18h11M4 5l1.6 1.6L7.6 5M4 11l1.6 1.6 2.4-2.4M4 17l1.6 1.6 2.4-2.4',
      },
      {
        to: '/projects',
        label: '项目管理',
        ready: true,
        icon: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z',
        planned: [
          '项目 CRUD 与归档（M2，写接口；建项目现靠任务挂靠隐式创建）',
          '目录绑定 + 一键打开项目目录（M2 Local Bridge）',
          '关联资料与知识计数（M3）',
        ],
      },
      {
        to: '/schedule',
        label: '日程安排',
        ready: true,
        icon: 'M7 3v4M17 3v4M4 9h16M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z',
        planned: [
          '日视图时间轴 + 事件 CRUD（M2-B 已交付）',
          '周视图',
          '任务与日程互转',
          '空闲时段智能排期',
        ],
      },
      {
        to: '/outcomes',
        label: '工作成果',
        ready: true,
        icon: 'M12 3l2.6 5.5 6 .8-4.4 4.1 1.1 6-5.3-2.9L6.7 19.4l1.1-6L3.4 9.3l6-.8L12 3z',
        planned: [
          '由各功能统一投递事件驱动更新（需求 10，M6）',
          '按周月汇总并可导出为周报素材（M3）',
        ],
      },
    ],
  },
  {
    key: 'info',
    label: '信息管理',
    items: [
      {
        to: '/inbox',
        label: '灵感收集',
        ready: true,
        icon: 'M4 4h16v10H4zM8 18h8M12 14v4',
        planned: [
          '文本 / 链接快速录入 + 一键转任务 / 资料（M2-B 已交付）',
          '一键转知识（M3 知识库）',
          '超 7 天未处理提醒（P1）',
        ],
      },
      {
        to: '/materials',
        label: '资料库',
        ready: true,
        icon: 'M4 6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6z',
        planned: [
          '链接 / 文件 / 笔记三类 + 状态流转（M2-B 已交付）',
          '文件定位与目录绑定（M2-C Local Bridge）',
          '全文抽取与预览（P1）',
          '标签、来源、关联任务',
        ],
      },
      {
        to: '/files',
        label: '文件管理',
        ready: true,
        icon: 'M6 3h7l4 4v14H6zM13 3v4h4',
        planned: [
          '目录白名单授权 + 懒加载树 + 扫描索引（M2-C 已交付，桌面端）',
          'Web / APP 形态只读展示后端副本（D-17）',
          'Pin 常用目录、最近打开（P1）',
        ],
      },
      {
        to: '/search',
        label: '全局搜索',
        ready: true,
        icon: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4.2-4.2',
        planned: [
          '跨任务 / 灵感 / 资料 / 文件名统一搜索（FTS5，M2-D 已交付）',
          '命令面板输入 ≥2 字同步出跨实体结果',
        ],
      },
    ],
  },
  {
    key: 'review',
    label: '复盘成长',
    items: [
      {
        to: '/reviews/daily',
        label: '每日复盘',
        ready: true,
        milestone: 'M3',
        icon: 'M5 4h14v16H5zM8 9h8M8 13h8M8 17h5',
        planned: [
          '自动拉取当天任务 / 成果 / 专注时长生成草稿（M3-B 已交付）',
          '做对了 / 待改进 / 明日计划 / 一句话 + 成稿定稿（定稿单向 D-27）',
          '隐私分级：private 复盘组长不可见（SECURITY §三，M-06 已锁定）',
        ],
      },
      {
        to: '/reports',
        label: '周报月报',
        ready: true,
        icon: 'M8 3h8l4 4v14H8zM16 3v4h4M11 12h6M11 16h6',
        planned: [
          '任务事实 + 同周期复盘摘录聚合生成 Markdown（M3-C 已交付，可编辑 / 复制 / 导出）',
          '提交给组长与批注（M4b-C 已交付：submitted/reviewed 徽章 + 批注区）',
        ],
      },
      {
        to: '/insights',
        label: '组内看板',
        ready: true,
        icon: 'M4 19V5M4 19h16M8 15l3-4 3 2 4-6',
        roles: ['leader', 'boss', 'admin', 'super_admin'],
        planned: [
          '组内今日概览：完成 / 逾期 / 专注 / 复盘成稿（M4b-C 已交付，口径同 /overview）',
          '数字点进成员任务列表（后续批次：/tasks 支持 owner 过滤）',
        ],
      },
      {
        to: '/kb',
        label: '个人知识库',
        ready: true,
        milestone: 'M3',
        icon: 'M4 5a2 2 0 0 1 2-2h5v18H6a2 2 0 0 1-2-2V5zM16 3h4v18h-4zM11 3v18',
        planned: [
          'Markdown 编辑 + 分类树 + 版本历史（M3-D 已交付；恢复 = 旧内容写回再落一版）',
          '发布短链与阅览 / 下载 / 分享计数（匿名可读，撤销即失效；个人计数卡在 M3-F）',
        ],
      },
      {
        to: '/experience',
        label: '经验素材库',
        ready: true,
        milestone: 'M3',
        icon: 'M9 3h6v3l3 5v2h-3v6H9v-6H6v-2l3-5V3z',
        planned: [
          '踩坑 / 技巧 / 话术 / 模板 / 案例 五类 + 标签（M3-E 已交付；类型创建后不可改）',
          'FTS 全文检索 + 从复盘/资料一键转素材（source_ref 回链）+ 离线入队',
          '被 AI 检索：「上次同类问题怎么解决」（后续批次）',
        ],
      },
    ],
  },
  {
    key: 'system',
    label: '系统管理',
    items: [
      {
        to: '/assistant',
        label: 'AI 工作助手',
        ready: true,
        icon: 'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3zM19 17l.8 2.2L22 20l-2.2.8L19 23l-.8-2.2L16 20l2.2-.8L19 17z',
      },
      {
        to: '/automation',
        label: '自动化规则',
        ready: true,
        icon: 'M13 2L4.5 13.5H11L9.5 22 19 10h-6.5L13 2z',
      },
      {
        to: '/system/data',
        label: '数据管理',
        ready: true,
        roles: ['admin', 'super_admin'],
        icon: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
        planned: [
          '备份 / 恢复两段式 + SHA256 清单，自动保留 14 份（M4b-D 已交付；恢复重启后生效）',
          '导出 / 导入（JSON 八表全量、CSV 单表只出）+ 存储占用（M4b-D 已交付）',
          '组管理（先建空组再互绑 §8.2）+ 审计日志查看；危险区（db:reset / 密钥轮换 / 注册开关）仅 super_admin（M4b-D 已交付）',
        ],
      },
      {
        to: '/settings',
        label: '设置中心',
        ready: true,
        icon: 'M21 6h-7M10 6H3M21 12h-9M8 12H3M21 18h-5M12 18H3M12 4v4M6 10v4M14 16v4',
      },
    ],
  },
  {
    key: 'me',
    label: '个人中心',
    items: [
      {
        to: '/me',
        label: '我的档案与偏好',
        ready: true,
        icon: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c0-3.6 3.6-6 8-6s8 2.4 8 6',
        planned: [
          '档案（头像 / 职位 / 所在组）；username 与角色只读，自助字段白名单可改（M4b-E 已交付）',
          '偏好：默认首屏 / 卡片排序 / 提醒时间写 users.ext；登录即直达默认首屏（M4b-E 已交付）',
          '我的成就与用量：评分卡 + 计数卡 + 本人行数切片（M4b-E 已交付）',
        ],
      },
      {
        to: '/me/sync',
        label: '同步与设备',
        ready: true,
        action: 'sync',
        icon: 'M4 12a8 8 0 0 1 13.7-5.7L20 8M20 12a8 8 0 0 1-13.7 5.7L4 16M20 4v4h-4M4 20v-4h4',
        planned: ['本机 outbox、游标滞后、其它设备最近同步时间'],
      },
    ],
  },
  {
    key: 'logout',
    label: '退出登录',
    items: [
      {
        to: '/logout',
        label: '退出登录',
        ready: true,
        action: 'logout',
        icon: 'M15 12H4M11 8l4 4-4 4M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4',
        planned: [
          '退出时确认框明示口径：只清理令牌与界面缓存，本地 SQLite / IndexedDB 一律保留（M4b-E 已交付）',
          '撤销当前 refresh token 后回到登录页；单机模式（AUTH_ENABLED=false）提示无需退出（M4b-E 已交付）',
          '退出前可选「先同步并备份」：沿用同步面板，不在退出流程里强耦合',
        ],
      },
    ],
  },
]

/** 退出登录的硬约束（SECURITY §四），侧栏注销动作与后续退出确认共用同一段口径。 */
export const LOGOUT_HINT =
  '退出只清理令牌与界面缓存，本地 SQLite 与 IndexedDB 一律保留——重新登录即恢复完整数据。' +
  '单机模式（AUTH_ENABLED=false）下无登录态，无需退出。'

export function findNavItem(to: string): NavItem | undefined {
  for (const section of NAV_SECTIONS) {
    const hit = section.items.find((i) => i.to === to)
    if (hit) return hit
  }
  return undefined
}
