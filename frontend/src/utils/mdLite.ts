/**
 * 极简 Markdown 行渲染（标题 / 列表 / 加粗），纯插值输出避免注入风险。
 *
 * 服务两处消费：ReportModal（报告弹窗）与 PublicDocView（公开分享页）。
 * 刻意不做完整 Markdown——正文本身就来自本系统，渲染目标只是「可读」，
 * 不引入第三方解析器的 XSS 面与体积。
 */
export interface MdPart {
  text: string
  strong: boolean
}

export interface MdLine {
  kind: 'h' | 'li' | 'p'
  parts: MdPart[]
}

export function renderMarkdownLines(md: string): MdLine[] {
  return md
    .split('\n')
    .filter((l) => l.trim())
    .map((raw) => {
      const text = raw
        .trim()
        .replace(/^#+\s*/, '')
        .replace(/^[-*]\s*/, '')
      const parts: MdPart[] = []
      let last = 0
      for (const m of text.matchAll(/\*\*(.+?)\*\*/g)) {
        const at = m.index ?? 0
        if (at > last) parts.push({ text: text.slice(last, at), strong: false })
        parts.push({ text: m[1], strong: true })
        last = at + m[0].length
      }
      if (last < text.length) parts.push({ text: text.slice(last), strong: false })
      const trimmed = raw.trim()
      const kind = trimmed.startsWith('#')
        ? 'h'
        : trimmed.startsWith('-') || trimmed.startsWith('*')
          ? 'li'
          : 'p'
      return { kind, parts }
    })
}