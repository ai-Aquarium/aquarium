import { essenceOf, inlineTypeForName, isHtmlFile } from "@/lib/http/file-headers";

export type FilePreviewKind =
  | "markdown"
  | "csv"
  | "json"
  | "text"
  | "image"
  | "pdf"
  | "audio"
  | "video"
  | "html"
  | "unsupported";

export const MAX_PREVIEW_BYTES = 2 * 1024 * 1024;

const MARKDOWN_EXTS = new Set(["md", "markdown", "mdx"]);
const CSV_EXTS = new Set(["csv", "tsv"]);
const JSON_EXTS = new Set(["json", "jsonl", "ndjson"]);
const TEXT_EXTS = new Set([
  "txt",
  "log",
  "yaml",
  "yml",
  "toml",
  "xml",
  "ini",
  "cfg",
  "conf",
  "env",
  "diff",
  "patch",
  "sql",
  "sh",
  "bash",
  "zsh",
  "fish",
  "py",
  "js",
  "jsx",
  "ts",
  "tsx",
  "mjs",
  "cjs",
  "css",
  "scss",
  "less",
  "go",
  "rs",
  "java",
  "kt",
  "c",
  "cc",
  "cpp",
  "h",
  "hpp",
  "rb",
  "php",
  "swift",
  "r",
  "rst",
  "tex",
  "dockerfile",
  "makefile",
  "gitignore",
]);

function extOf(filename: string | null | undefined): string {
  const name = (filename ?? "").trim();
  const base = name.split(/[\\/]/).pop() ?? "";
  const match = /\.([A-Za-z0-9]+)$/.exec(base);
  if (match) return match[1].toLowerCase();
  const lower = base.toLowerCase();
  if (lower === "dockerfile" || lower === "makefile") return lower;
  return "";
}

/** Classify how a file can be previewed inline inside the browser dialog. */
export function filePreviewKind(
  filename?: string | null,
  mime?: string | null,
): FilePreviewKind {
  const type = essenceOf(mime);
  const ext = extOf(filename);

  if (isHtmlFile(type, filename)) return "html";

  if (type === "text/markdown" || type === "text/x-markdown" || MARKDOWN_EXTS.has(ext)) {
    return "markdown";
  }
  if (type === "text/csv" || type === "text/tab-separated-values" || CSV_EXTS.has(ext)) {
    return "csv";
  }
  if (type === "application/json" || type === "text/json" || JSON_EXTS.has(ext)) {
    return "json";
  }
  if (type === "application/pdf" || ext === "pdf") {
    return "pdf";
  }

  const effective =
    type && type !== "application/octet-stream"
      ? type
      : (inlineTypeForName(filename) ?? "");

  if (effective.startsWith("image/") && effective !== "image/svg+xml") {
    return "image";
  }
  if (effective.startsWith("audio/")) return "audio";
  if (effective.startsWith("video/")) return "video";

  if (
    (type.startsWith("text/") && type !== "text/html") ||
    type === "application/xml" ||
    type === "application/x-yaml" ||
    type === "application/yaml" ||
    type === "application/toml" ||
    TEXT_EXTS.has(ext)
  ) {
    return "text";
  }

  return "unsupported";
}

/** Whether the inline FilePreviewDialog can show this file in the browser. */
export function isPreviewableFile(
  filename?: string | null,
  mime?: string | null,
): boolean {
  return filePreviewKind(filename, mime) !== "unsupported";
}

/** Whether a CSV/TSV file should be parsed with tab delimiters. */
export function isTsvFile(filename?: string | null, mime?: string | null): boolean {
  return essenceOf(mime) === "text/tab-separated-values" || extOf(filename) === "tsv";
}

/**
 * Parse RFC-4180-style CSV/TSV text into rows, stopping after `maxRows`
 * so large sheets render quickly.
 */
export function parseCsvRows(
  text: string,
  delimiter: "," | "\t" = ",",
  maxRows = 500,
): { rows: string[][]; truncated: boolean } {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let truncated = false;

  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"' && field.length === 0) {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(field);
      field = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      field = "";
      if (row.length > 1 || row[0] !== "") rows.push(row);
      row = [];
      if (rows.length >= maxRows) {
        if (i + 1 < text.length) truncated = true;
        break;
      }
    } else {
      field += ch;
    }
  }

  if (!truncated && (field.length > 0 || row.length > 0)) {
    row.push(field);
    rows.push(row);
  }

  return { rows, truncated };
}
