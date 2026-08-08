const DEFAULT_ROWS = 160;
const DEFAULT_COLUMNS = 200;

const APPROVAL_PROMPT = /would you like to|do you want to proceed|approval required|permission required|requires approval|needs approval|requesting permission|grant permission|allow this command|allow this action|approve this command|approve this action|choose an approval mode|select an approval mode/i;
const APPROVAL_FOOTER = /yes, proceed|yes, and|no, and|press enter|esc to cancel|full access|^(?:[>›o●○]\s*)?\d+\.\s*(?:yes|no)\b/i;
const APPROVAL_NOTE = /^(?:contains\b|reason\s*:|risk\s*:|requested because\b|this command\b|requires\b)/i;

export interface ScreenApprovalSummary {
  prompt: string;
  content: string;
  notes: string[];
  truncated: boolean;
}

function timelinePayload(row: unknown): Record<string, unknown> {
  if (!row || typeof row !== "object") return {};
  const source = row as Record<string, unknown>;
  const payload = source.payload && typeof source.payload === "object"
    ? source.payload as Record<string, unknown>
    : source;
  return payload.item && typeof payload.item === "object"
    ? payload.item as Record<string, unknown>
    : payload;
}

function javascriptStringField(source: string, field: string): string {
  const escapedField = field.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = source.match(new RegExp(`(?:^|[{,])\\s*(?:["']${escapedField}["']|${escapedField})\\s*:\\s*("(?:\\\\.|[^"\\\\])*")`, "s"));
  if (!match) return "";
  try {
    return JSON.parse(match[1]);
  } catch {
    return "";
  }
}

function boundedApprovalContent(content: string): { content: string; truncated: boolean } {
  const lines = content.trim().split(/\r?\n/);
  const maxLines = 24;
  const truncated = lines.length > maxLines;
  return {
    content: (truncated ? lines.slice(-maxLines) : lines).join("\n"),
    truncated,
  };
}

export function extractTimelineApprovalSummary(rows: unknown[]): ScreenApprovalSummary | null {
  const completedCalls = new Set<string>();
  const pendingCalls: Array<{ callId: string; input: string }> = [];

  rows.forEach((row, index) => {
    const payload = timelinePayload(row);
    const type = String(payload.type || "");
    const callId = String(payload.call_id || payload.id || `timeline-${index}`);
    if (type === "custom_tool_call_output" || type === "function_call_output") {
      completedCalls.add(callId);
      return;
    }
    if (type !== "custom_tool_call" && type !== "function_call") return;
    const input = typeof payload.input === "string"
      ? payload.input
      : typeof payload.arguments === "string"
        ? payload.arguments
        : "";
    if (!/sandbox_permissions\s*["']?\s*:\s*["']require_escalated["']/i.test(input)) return;
    pendingCalls.push({ callId, input });
  });

  const pending = pendingCalls.filter((call) => !completedCalls.has(call.callId)).at(-1);
  if (!pending) return null;
  const command = javascriptStringField(pending.input, "cmd");
  const justification = javascriptStringField(pending.input, "justification");
  const workdir = javascriptStringField(pending.input, "workdir");
  const bounded = boundedApprovalContent(command || pending.input);
  return {
    prompt: "需要额外权限",
    content: bounded.content,
    notes: [
      justification ? `说明：${justification}` : "",
      workdir ? `工作目录：${workdir}` : "",
    ].filter(Boolean),
    truncated: bounded.truncated,
  };
}

export function extractScreenApprovalSummary(frame: string): ScreenApprovalSummary | null {
  const lines = frame.split(/\r?\n/).map((line) => line.trimEnd());
  const nonEmpty = lines.filter((line) => line.trim());
  if (!nonEmpty.length || !APPROVAL_FOOTER.test(nonEmpty[nonEmpty.length - 1].trim())) return null;

  let promptIndex = -1;
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    if (APPROVAL_PROMPT.test(lines[index])) {
      promptIndex = index;
      break;
    }
  }
  if (promptIndex < 0) return null;

  const before = lines.slice(0, promptIndex);
  while (before.length && !before[before.length - 1].trim()) before.pop();
  const notes: string[] = [];
  while (before.length && APPROVAL_NOTE.test(before[before.length - 1].trim())) {
    notes.unshift(before.pop()!.trim());
    while (before.length && !before[before.length - 1].trim()) before.pop();
  }

  const lastBlank = before.lastIndexOf("");
  const trailingBlock = before.slice(lastBlank + 1).filter((line) => line.trim());
  if (lastBlank >= 0 && trailingBlock.length === 1 && !/[;&|$()[\]{}=]/.test(trailingBlock[0])) {
    notes.unshift(trailingBlock[0].trim());
    before.splice(lastBlank);
    while (before.length && !before[before.length - 1].trim()) before.pop();
  }

  const maxContentLines = 24;
  const truncated = before.length > maxContentLines;
  const contentLines = before.slice(-maxContentLines);
  while (contentLines.length && !contentLines[0].trim()) contentLines.shift();
  return {
    prompt: lines[promptIndex].trim(),
    content: contentLines.join("\n").trim(),
    notes,
    truncated,
  };
}

function parameterValues(raw: string): number[] {
  const normalized = raw.replace(/^[?!>]+/, "");
  if (!normalized) return [];
  return normalized.split(";").map((value) => {
    const parsed = Number.parseInt(value, 10);
    return Number.isFinite(parsed) ? parsed : 0;
  });
}

function cellWidth(character: string): number {
  const code = character.codePointAt(0) || 0;
  if (
    code >= 0x1100 && (
      code <= 0x115f ||
      code === 0x2329 || code === 0x232a ||
      (code >= 0x2e80 && code <= 0xa4cf && code !== 0x303f) ||
      (code >= 0xac00 && code <= 0xd7a3) ||
      (code >= 0xf900 && code <= 0xfaff) ||
      (code >= 0xfe10 && code <= 0xfe19) ||
      (code >= 0xfe30 && code <= 0xfe6f) ||
      (code >= 0xff00 && code <= 0xff60) ||
      (code >= 0xffe0 && code <= 0xffe6) ||
      (code >= 0x1f300 && code <= 0x1faff) ||
      (code >= 0x20000 && code <= 0x3fffd)
    )
  ) return 2;
  return 1;
}

export function renderTerminalCapture(capture: string, maxLines = DEFAULT_ROWS): string {
  const screen: Array<Array<string | undefined>> = [];
  let row = 0;
  let column = 0;
  let savedRow = 0;
  let savedColumn = 0;
  let scrollTop = 0;
  let scrollBottom = DEFAULT_ROWS - 1;

  const lineAt = (index: number) => {
    while (screen.length <= index) screen.push([]);
    return screen[index];
  };
  const scrollUp = (count = 1) => {
    lineAt(scrollBottom);
    for (let offset = 0; offset < count; offset += 1) {
      screen.splice(scrollTop, 1);
      screen.splice(scrollBottom, 0, []);
    }
  };
  const moveDown = () => {
    if (row >= scrollBottom) scrollUp();
    else row += 1;
  };
  const write = (character: string) => {
    const line = lineAt(row);
    line[column] = character;
    const width = cellWidth(character);
    if (width === 2) line[column + 1] = "";
    column = Math.min(DEFAULT_COLUMNS - 1, column + width);
  };

  let index = 0;
  while (index < capture.length) {
    const code = capture.charCodeAt(index);
    if (code === 0x1b) {
      const next = capture[index + 1];
      if (next === "[") {
        let end = index + 2;
        while (end < capture.length) {
          const candidate = capture.charCodeAt(end);
          if (candidate >= 0x40 && candidate <= 0x7e) break;
          end += 1;
        }
        if (end >= capture.length) break;
        const final = capture[end];
        const values = parameterValues(capture.slice(index + 2, end));
        const first = values[0] || 1;
        if (final === "H" || final === "f") {
          row = Math.max(0, (values[0] || 1) - 1);
          column = Math.max(0, (values[1] || 1) - 1);
        } else if (final === "A") row = Math.max(scrollTop, row - first);
        else if (final === "B") row = Math.min(scrollBottom, row + first);
        else if (final === "C") column = Math.min(DEFAULT_COLUMNS - 1, column + first);
        else if (final === "D") column = Math.max(0, column - first);
        else if (final === "E") { row = Math.min(scrollBottom, row + first); column = 0; }
        else if (final === "F") { row = Math.max(scrollTop, row - first); column = 0; }
        else if (final === "G") column = Math.max(0, first - 1);
        else if (final === "d") row = Math.max(0, first - 1);
        else if (final === "J") {
          const mode = values[0] || 0;
          if (mode === 2 || mode === 3) screen.length = 0;
          else if (mode === 0) {
            lineAt(row).length = column;
            screen.splice(row + 1);
          }
        } else if (final === "K") {
          const mode = values[0] || 0;
          const line = lineAt(row);
          if (mode === 2) screen[row] = [];
          else if (mode === 1) for (let cell = 0; cell <= column; cell += 1) line[cell] = " ";
          else line.length = column;
        } else if (final === "P") lineAt(row).splice(column, first);
        else if (final === "@") lineAt(row).splice(column, 0, ...Array(first).fill(" "));
        else if (final === "X") {
          const line = lineAt(row);
          for (let cell = column; cell < column + first; cell += 1) line[cell] = " ";
        } else if (final === "S") scrollUp(first);
        else if (final === "r") {
          scrollTop = Math.max(0, (values[0] || 1) - 1);
          scrollBottom = Math.max(scrollTop, (values[1] || DEFAULT_ROWS) - 1);
          row = 0;
          column = 0;
        } else if (final === "s") { savedRow = row; savedColumn = column; }
        else if (final === "u") { row = savedRow; column = savedColumn; }
        index = end + 1;
        continue;
      }
      if (next === "]") {
        index += 2;
        while (index < capture.length && capture.charCodeAt(index) !== 0x07) {
          if (capture.charCodeAt(index) === 0x1b && capture[index + 1] === "\\") { index += 2; break; }
          index += 1;
        }
        if (capture.charCodeAt(index) === 0x07) index += 1;
        continue;
      }
      if (next === "(" || next === ")") index += 3;
      else if (next === "7") { savedRow = row; savedColumn = column; index += 2; }
      else if (next === "8") { row = savedRow; column = savedColumn; index += 2; }
      else if (next === "D") { moveDown(); index += 2; }
      else if (next === "E") { moveDown(); column = 0; index += 2; }
      else index += 2;
      continue;
    }
    if (code === 0x0d) { column = 0; index += 1; continue; }
    if (code === 0x0a) { moveDown(); index += 1; continue; }
    if (code === 0x08) { column = Math.max(0, column - 1); index += 1; continue; }
    if (code === 0x09) { column = Math.min(DEFAULT_COLUMNS - 1, (Math.floor(column / 8) + 1) * 8); index += 1; continue; }
    if (code < 0x20 || code === 0x7f) { index += 1; continue; }
    const point = capture.codePointAt(index) || code;
    const character = String.fromCodePoint(point);
    write(character);
    index += character.length;
  }

  const rendered = screen.map((line) => {
    let last = line.length - 1;
    while (last >= 0 && (!line[last] || /^\s$/.test(line[last] || ""))) last -= 1;
    if (last < 0) return "";
    return Array.from({ length: last + 1 }, (_, cell) => line[cell] ?? " ").join("");
  });
  while (rendered.length && !rendered[0]) rendered.shift();
  while (rendered.length && !rendered[rendered.length - 1]) rendered.pop();
  return (maxLines > 0 ? rendered.slice(-maxLines) : rendered).join("\n");
}
