"use client";

import React from "react";

// 轻量 Markdown 渲染：只覆盖近期简报用到的语法（标题 / 引用 / 表格 / 列表 / 分隔线 / 加粗 / 链接 / [S#]）
function splitUrlTail(url) {
  const m = url.match(/^(.*?)([。，；：、）)】」]+)$/);
  return m ? [m[1], m[2]] : [url, ""];
}

function renderInline(text, keyPrefix = "i") {
  const nodes = [];
  const pattern = /(\*\*[^*]+\*\*|https?:\/\/[^\s<>"）)】]+|\[S\d+\])/g;
  let last = 0;
  let match;
  let idx = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      nodes.push(<strong key={`${keyPrefix}-${idx++}`}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("http")) {
      const [href, tail] = splitUrlTail(token);
      nodes.push(
        <a key={`${keyPrefix}-${idx++}`} href={href} target="_blank" rel="noreferrer">
          {href}
        </a>
      );
      if (tail) nodes.push(tail);
    } else {
      nodes.push(
        <span key={`${keyPrefix}-${idx++}`} className="md-src">
          {token}
        </span>
      );
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function isTableSep(line) {
  return /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(line) && line.includes("-");
}

function splitRow(line) {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

export default function MarkdownLite({ text }) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      blocks.push(<hr key={key++} />);
      i += 1;
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = heading[1].length;
      const content = renderInline(heading[2], `h${key}`);
      if (level === 1) blocks.push(<h1 key={key++}>{content}</h1>);
      else if (level === 2) blocks.push(<h2 key={key++}>{content}</h2>);
      else blocks.push(<h3 key={key++}>{content}</h3>);
      i += 1;
      continue;
    }
    if (line.startsWith(">")) {
      const quote = [];
      while (i < lines.length && lines[i].startsWith(">")) {
        quote.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push(
        <blockquote key={key++}>
          {quote.map((q, qi) => (
            <p key={qi}>{renderInline(q, `q${key}-${qi}`)}</p>
          ))}
        </blockquote>
      );
      continue;
    }
    if (line.trim().startsWith("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const head = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(splitRow(lines[i]));
        i += 1;
      }
      blocks.push(
        <div className="md-table-wrap" key={key++}>
          <table className="data">
            <thead>
              <tr>
                {head.map((h, hi) => (
                  <th key={hi}>{renderInline(h, `th${key}-${hi}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri}>
                  {row.map((cell, ci) => (
                    <td key={ci}>{renderInline(cell, `td${key}-${ri}-${ci}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={key++}>
          {items.map((it, ii) => (
            <li key={ii}>{renderInline(it, `li${key}-${ii}`)}</li>
          ))}
        </ul>
      );
      continue;
    }
    // ▌ 分为要点：标题行与正文分开，视觉更像券商点评
    const point = line.match(/^▌\s*(.*)$/);
    if (point) {
      const title = point[1];
      i += 1;
      const body = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^#{1,4}\s/.test(lines[i]) &&
        !lines[i].startsWith("▌") &&
        !lines[i].trim().startsWith("|") &&
        !/^---+$/.test(lines[i].trim()) &&
        !lines[i].startsWith(">")
      ) {
        body.push(lines[i]);
        i += 1;
      }
      blocks.push(
        <div className="md-point" key={key++}>
          <div className="md-point-title">▌ {renderInline(title, `pt${key}`)}</div>
          {body.map((b, bi) => (
            <p key={bi}>{renderInline(b, `pb${key}-${bi}`)}</p>
          ))}
        </div>
      );
      continue;
    }
    // 普通段落（连续非空行合并）
    const para = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^#{1,4}\s/.test(lines[i]) &&
      !lines[i].startsWith(">") &&
      !lines[i].startsWith("▌") &&
      !lines[i].trim().startsWith("|") &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^---+$/.test(lines[i].trim())
    ) {
      para.push(lines[i]);
      i += 1;
    }
    blocks.push(<p key={key++}>{renderInline(para.join("\n"), `p${key}`)}</p>);
  }
  return <div className="md-body">{blocks}</div>;
}
