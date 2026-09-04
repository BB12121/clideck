interface ClipboardWriter {
  writeText(value: string): Promise<void>;
}

export async function copyMarkdown(markdown: string, clipboard: ClipboardWriter | undefined = navigator.clipboard): Promise<void> {
  if (!markdown.trim()) throw new Error("当前笔记没有可复制的内容。");
  if (!clipboard?.writeText) throw new Error("当前环境不支持写入剪贴板。");
  await clipboard.writeText(markdown);
}

export function downloadMarkdown(markdown: string, title: string): string {
  if (!markdown.trim()) throw new Error("当前笔记没有可导出的内容。");
  const filename = `${safeFilename(title)}.md`;
  const url = URL.createObjectURL(new Blob([markdown], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return filename;
}

export function safeFilename(value: string): string {
  const cleaned = value
    .replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/[. ]+$/g, "")
    .slice(0, 120);
  return cleaned || "video-note";
}
