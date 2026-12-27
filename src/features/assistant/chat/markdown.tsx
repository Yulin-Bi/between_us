import type { ReactNode } from "react";

/**
 * Markdown 安全子集渲染：标题 / 段落 / 引用 / 无序有序列表 / 分隔线 /
 * 围栏代码块 / **加粗** / `行内代码`。
 * 全部输出 React 节点，不做任何 HTML 透传，天然免疫注入。
 * 未覆盖的 Markdown 语法按纯文本显示；段落内换行由 CSS pre-wrap 保留。
 */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let index = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**"))
      nodes.push(
        <strong key={`${keyPrefix}-b${index}`}>{token.slice(2, -2)}</strong>,
      );
    else
      nodes.push(
        <code key={`${keyPrefix}-c${index}`} className="chat-code-inline">
          {token.slice(1, -1)}
        </code>,
      );
    last = match.index + token.length;
    index++;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

/** 流式中还没等到闭合标记时，不要把 ** 或 ` 半截符号露给用户。 */
function hidePartialInline(text: string): string {
  const boldMarks = text.match(/\*\*/g)?.length ?? 0;
  if (boldMarks % 2 === 1) {
    const pos = text.lastIndexOf("**");
    return text.slice(0, pos) + text.slice(pos + 2);
  }
  const codeMarks = text.match(/`/g)?.length ?? 0;
  if (codeMarks % 2 === 1) {
    const pos = text.lastIndexOf("`");
    return text.slice(0, pos) + text.slice(pos + 1);
  }
  return text;
}

const BULLET = /^\s*[-*•]\s+/;
const ORDERED = /^\s*\d+[.、]\s+/;
const HEADING = /^(#{1,3})\s+(.*)$/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;

export function Markdown({
  text,
  streaming = false,
}: {
  text: string;
  streaming?: boolean;
}) {
  const source = streaming ? hidePartialInline(text) : text;
  const lines = source.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        body.push(lines[i]);
        i++;
      }
      i++; // 跳过收尾围栏（流式中未闭合时也照常显示已到内容）
      blocks.push(
        <pre key={key++} className="chat-code-block">
          <code>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      const level = heading[1].length;
      const Tag = level === 1 ? "h2" : level === 2 ? "h2" : "h3";
      blocks.push(
        <Tag key={key++}>{renderInline(heading[2], `h${key}`)}</Tag>,
      );
      i++;
      continue;
    }
    if (line.trimStart().startsWith(">")) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith(">")) {
        quote.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      blocks.push(
        <blockquote key={key++}>
          <p>{renderInline(quote.join("\n"), `q${key}`)}</p>
        </blockquote>,
      );
      continue;
    }
    if (RULE.test(line)) {
      blocks.push(<hr key={key++} />);
      i++;
      continue;
    }
    if (BULLET.test(line) || ORDERED.test(line)) {
      const ordered = ORDERED.test(line);
      const items: string[] = [];
      while (i < lines.length && (ordered ? ORDERED : BULLET).test(lines[i])) {
        items.push(lines[i].replace(ordered ? ORDERED : BULLET, ""));
        i++;
      }
      const List = ordered ? "ol" : "ul";
      blocks.push(
        <List key={key++} className="chat-list">
          {items.map((item, j) => (
            <li key={j}>{renderInline(item, `l${key}-${j}`)}</li>
          ))}
        </List>,
      );
      continue;
    }
    if (line.trim() === "") {
      i++;
      continue;
    }
    const paragraph: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].startsWith("```") &&
      !HEADING.test(lines[i]) &&
      !lines[i].trimStart().startsWith(">") &&
      !RULE.test(lines[i]) &&
      !BULLET.test(lines[i]) &&
      !ORDERED.test(lines[i])
    ) {
      paragraph.push(lines[i]);
      i++;
    }
    blocks.push(
      <p key={key++}>{renderInline(paragraph.join("\n"), `p${key}`)}</p>,
    );
  }
  return <div className="chat-markdown">{blocks}</div>;
}
