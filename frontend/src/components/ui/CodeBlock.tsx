import { useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";

const SQL_KEYWORDS = new Set([
  "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IN", "IS", "NULL", "TRUE", "FALSE",
  "ORDER", "BY", "ASC", "DESC", "NULLS", "FIRST", "LAST", "LIMIT", "OFFSET", "JOIN",
  "INNER", "LEFT", "RIGHT", "FULL", "OUTER", "CROSS", "ON", "GROUP", "HAVING", "WITH",
  "AS", "UNION", "ALL", "INTERSECT", "EXCEPT", "BETWEEN", "LIKE", "ILIKE", "EXISTS",
  "CREATE", "INDEX", "CONCURRENTLY", "DROP", "IF", "TABLE", "ALTER", "ROLE", "GRANT",
  "TO", "SET", "SHOW", "EXPLAIN", "ANALYZE", "BUFFERS", "FORMAT", "JSON", "DISTINCT",
  "CASE", "WHEN", "THEN", "ELSE", "END", "COUNT", "SUM", "AVG", "MIN", "MAX",
]);

function highlightSql(sql: string): ReactNode[] {
  const regex = /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:''|[^'])*'|\$\d+|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;
  const parts: ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = regex.exec(sql)) !== null) {
    if (match.index > lastIndex) {
      parts.push(sql.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("--") || token.startsWith("/*")) {
      parts.push(<span key={key++} className="tok-cmt">{token}</span>);
    } else if (token.startsWith("'")) {
      parts.push(<span key={key++} className="tok-str">{token}</span>);
    } else if (token.startsWith("$")) {
      parts.push(<span key={key++} className="tok-param">{token}</span>);
    } else if (/^\d/.test(token)) {
      parts.push(<span key={key++} className="tok-num">{token}</span>);
    } else if (SQL_KEYWORDS.has(token.toUpperCase())) {
      parts.push(<span key={key++} className="tok-kw">{token}</span>);
    } else {
      parts.push(token);
    }
    lastIndex = regex.lastIndex;
  }
  if (lastIndex < sql.length) {
    parts.push(sql.slice(lastIndex));
  }
  return parts;
}

export function CodeBlock({
  code,
  label = "SQL",
  copyable = true,
  maxHeight,
}: {
  code: string;
  label?: string;
  copyable?: boolean;
  maxHeight?: number;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };

  return (
    <div className="qc-code-shell">
      <div className="qc-code-bar">
        <span>{label}</span>
        {copyable && (
          <button type="button" className="qc-code-copy" onClick={() => void handleCopy()}>
            {copied ? <Check size={12} /> : <Copy size={12} />}
            {copied ? "Copied" : "Copy"}
          </button>
        )}
      </div>
      <pre
        className="qc-code-pre"
        style={maxHeight ? { maxHeight, overflowY: "auto" } : undefined}
      >
        {/(SQL|DDL)/i.test(label) ? highlightSql(code) : code}
      </pre>
    </div>
  );
}
