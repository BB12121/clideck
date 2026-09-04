import {
  FileCode2,
  FileImage,
  FoldVertical,
  Focus,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Network,
  UnfoldVertical,
  Workflow,
} from "lucide-react";
import type { IPureNode } from "markmap-common";
import { Transformer } from "markmap-lib";
import { Markmap } from "markmap-view";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { safeFilename } from "./noteArtifacts";

interface StudyMindMapProps {
  markdown: string;
  title: string;
  onNotify?: (message: string, tone: "success" | "error") => void;
}

type ExportKind = "svg" | "png" | "html" | "xmind";

const transformer = new Transformer();
const branchColors = ["#df744f", "#3f7564", "#57758a", "#9b725e", "#756a91", "#557f81"];

export default function StudyMindMap({ markdown, title, onNotify }: StudyMindMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const markmapRef = useRef<Markmap | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [exporting, setExporting] = useState<ExportKind | "">("");
  const transformed = useMemo(() => transformer.transform(markdown), [markdown]);
  const nodeCount = useMemo(() => countNodes(transformed.root), [transformed.root]);

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const markmap = Markmap.create(svg, {
      autoFit: false,
      duration: 320,
      embedGlobalCSS: true,
      fitRatio: 0.92,
      initialExpandLevel: 2,
      maxInitialScale: 1.15,
      maxWidth: 280,
      nodeMinHeight: 18,
      paddingX: 13,
      pan: true,
      scrollForPan: false,
      spacingHorizontal: 86,
      spacingVertical: 9,
      toggleRecursively: false,
      zoom: true,
      color: (node) => branchColors[Math.max(0, node.state.depth - 1) % branchColors.length],
      lineWidth: (node) => node.state.depth <= 1 ? 3.1 : 2,
    });
    markmapRef.current = markmap;
    void markmap.setData(cloneNode(transformed.root)).then(() => markmap.fit());
    return () => {
      markmap.destroy();
      markmapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const markmap = markmapRef.current;
    if (!markmap) return;
    void markmap.setData(cloneNode(transformed.root)).then(() => markmap.fit());
  }, [transformed.root]);

  useEffect(() => {
    const handleFullscreen = () => setIsFullscreen(document.fullscreenElement === containerRef.current);
    document.addEventListener("fullscreenchange", handleFullscreen);
    return () => document.removeEventListener("fullscreenchange", handleFullscreen);
  }, []);

  const fit = useCallback(() => {
    void markmapRef.current?.fit();
  }, []);

  const showLevel = useCallback((level: number) => {
    const markmap = markmapRef.current;
    if (!markmap) return;
    void markmap.setData(cloneNode(transformed.root), { initialExpandLevel: level }).then(() => markmap.fit());
  }, [transformed.root]);

  async function toggleFullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await containerRef.current?.requestFullscreen();
    } catch (reason) {
      onNotify?.(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }

  async function runExport(kind: ExportKind) {
    if (!svgRef.current || !markmapRef.current || exporting) return;
    setExporting(kind);
    try {
      await markmapRef.current.fit();
      await nextPaint();
      if (kind === "svg") exportSvg(svgRef.current, title);
      if (kind === "png") await exportPng(svgRef.current, title);
      if (kind === "html") exportHtml(transformed.root, title);
      if (kind === "xmind") await exportXMind(transformed.root, title);
      onNotify?.(`已导出 ${kind.toUpperCase()} 思维导图`, "success");
    } catch (reason) {
      onNotify?.(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setExporting("");
    }
  }

  return (
    <div className="study-mindmap" ref={containerRef}>
      <div className="study-mindmap-meta">
        <span><Network size={13} />整篇知识图谱</span>
        <small>{nodeCount} 个知识节点 · 拖动浏览 · 滚轮缩放 · 点击节点收起</small>
      </div>
      <div className="study-mindmap-actions" aria-label="思维导图操作">
        <button type="button" onClick={fit} title="适合画布" aria-label="让思维导图适合画布"><Focus size={14} /><span>适合画布</span></button>
        <button type="button" onClick={() => showLevel(2)} title="恢复层级概览" aria-label="恢复思维导图层级概览"><FoldVertical size={14} /><span>概览</span></button>
        <button type="button" onClick={() => showLevel(-1)} title="展开全部节点" aria-label="展开思维导图全部节点"><UnfoldVertical size={14} /><span>展开全部</span></button>
        <i aria-hidden="true" />
        <ExportButton label="导出 SVG" shortLabel="SVG" busy={exporting === "svg"} icon={<Workflow size={13} />} onClick={() => void runExport("svg")} />
        <ExportButton label="导出 PNG" shortLabel="PNG" busy={exporting === "png"} icon={<FileImage size={13} />} onClick={() => void runExport("png")} />
        <ExportButton label="导出交互式 HTML" shortLabel="HTML" busy={exporting === "html"} icon={<FileCode2 size={13} />} onClick={() => void runExport("html")} />
        <ExportButton label="导出 XMind" shortLabel="XMind" busy={exporting === "xmind"} icon={<Network size={13} />} onClick={() => void runExport("xmind")} />
        <i aria-hidden="true" />
        <button type="button" onClick={() => void toggleFullscreen()} title={isFullscreen ? "退出全屏" : "全屏查看"} aria-label={isFullscreen ? "退出思维导图全屏" : "全屏查看思维导图"}>{isFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}<span>{isFullscreen ? "退出" : "全屏"}</span></button>
      </div>
      <svg ref={svgRef} className="study-mindmap-canvas" aria-label={`${title}思维导图`} />
    </div>
  );
}

function ExportButton({ label, shortLabel, busy, icon, onClick }: { label: string; shortLabel: string; busy: boolean; icon: React.ReactNode; onClick: () => void }) {
  return <button type="button" disabled={busy} onClick={onClick} title={label} aria-label={label}>{busy ? <LoaderCircle className="spin" size={13} /> : icon}<span>{shortLabel}</span></button>;
}

function countNodes(node: IPureNode): number {
  return 1 + node.children.reduce((total, child) => total + countNodes(child), 0);
}

function cloneNode(node: IPureNode): IPureNode {
  return {
    content: node.content,
    payload: node.payload ? { ...node.payload } : undefined,
    children: node.children.map(cloneNode),
  };
}

function nextPaint(): Promise<void> {
  return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
}

function downloadableSvg(svg: SVGSVGElement): { source: string; width: number; height: number } {
  const width = Math.max(800, Math.round(svg.clientWidth || svg.width.baseVal.value || 800));
  const height = Math.max(600, Math.round(svg.clientHeight || svg.height.baseVal.value || 600));
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink");
  clone.setAttribute("viewBox", `0 0 ${width} ${height}`);
  clone.setAttribute("width", String(width));
  clone.setAttribute("height", String(height));
  const background = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  background.setAttribute("width", "100%");
  background.setAttribute("height", "100%");
  background.setAttribute("fill", "#f8f8f3");
  clone.insertBefore(background, clone.firstChild);
  const style = document.createElementNS("http://www.w3.org/2000/svg", "style");
  style.textContent = mindmapExportCss;
  clone.insertBefore(style, clone.firstChild);
  return { source: new XMLSerializer().serializeToString(clone), width, height };
}

function exportSvg(svg: SVGSVGElement, title: string) {
  const { source } = downloadableSvg(svg);
  downloadBlob(new Blob([source], { type: "image/svg+xml;charset=utf-8" }), `${safeFilename(title)}-思维导图.svg`);
}

async function exportPng(svg: SVGSVGElement, title: string) {
  const { source, width, height } = downloadableSvg(svg);
  const scale = Math.min(3, 4096 / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d");
  if (!context) throw new Error("当前浏览器无法生成 PNG 图片。");
  context.fillStyle = "#f8f8f3";
  context.fillRect(0, 0, canvas.width, canvas.height);
  const image = await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(source)}`);
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob((value) => value ? resolve(value) : reject(new Error("PNG 图片生成失败。")), "image/png"));
  downloadBlob(blob, `${safeFilename(title)}-思维导图.png`);
}

function exportHtml(root: IPureNode, title: string) {
  const safeTitle = escapeHtml(title || "思维导图");
  const data = JSON.stringify(root).replace(/</g, "\\u003c");
  const html = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>${safeTitle} · 思维导图</title>
  <style>html,body,#mindmap{width:100%;height:100%;margin:0}body{background:#f8f8f3}#mindmap{display:block}</style>
  <script src="https://cdn.jsdelivr.net/npm/d3@7"></script>
  <script src="https://cdn.jsdelivr.net/npm/markmap-view@0.18.10"></script>
</head>
<body>
  <svg id="mindmap"></svg>
  <script>const mm=markmap.Markmap.create(document.querySelector('#mindmap'),{fitRatio:.92,maxWidth:280,spacingHorizontal:86,spacingVertical:9},${data});mm.fit();</script>
</body>
</html>`;
  downloadBlob(new Blob([html], { type: "text/html;charset=utf-8" }), `${safeFilename(title)}-思维导图.html`);
}

async function exportXMind(root: IPureNode, title: string) {
  const { default: JSZip } = await import("jszip");
  const sheetId = createId();
  const content = [{
    id: sheetId,
    class: "sheet",
    title: plainText(title) || "思维导图",
    rootTopic: toXMindNode(root),
    topicPositioning: "fixed",
  }];
  const zip = new JSZip();
  zip.file("content.json", JSON.stringify(content, null, 2));
  zip.file("metadata.json", JSON.stringify({ creator: { name: "CliDeck", version: "1.0.0" } }, null, 2));
  zip.file("manifest.json", JSON.stringify({ "file-entries": { "content.json": {}, "metadata.json": {} } }, null, 2));
  downloadBlob(await zip.generateAsync({ type: "blob" }), `${safeFilename(title)}-思维导图.xmind`);
}

function toXMindNode(node: IPureNode): Record<string, unknown> {
  const result: Record<string, unknown> = {
    id: createId(),
    class: "topic",
    title: plainText(node.content) || "未命名节点",
  };
  if (node.children.length) result.children = { attached: node.children.map(toXMindNode) };
  return result;
}

function plainText(html: string): string {
  const element = document.createElement("div");
  element.innerHTML = html || "";
  return (element.textContent || "").trim();
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character] || character);
}

function createId(): string {
  return globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function loadImage(source: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("思维导图图片加载失败。"));
    image.src = source;
  });
}

const mindmapExportCss = `
  .markmap-node>circle{stroke-width:1.8px;fill:#f8f8f3}
  .markmap-node>foreignObject>div{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#263c43;line-height:1.45}
  .markmap-link{fill:none;stroke-opacity:.72}
`;
