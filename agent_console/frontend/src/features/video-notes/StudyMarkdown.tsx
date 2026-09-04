import { Check, Clock3, Copy, ExternalLink, Play } from "lucide-react";
import { Children, isValidElement, lazy, Suspense, useState, type KeyboardEvent, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import Zoom from "react-medium-image-zoom";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { normalizeLatexDelimiters } from "../../lib/markdown";

const StudyCodeHighlighter = lazy(() => import("./StudyCodeHighlighter"));

interface StudyMarkdownProps {
  children: string;
  assetBaseUrl?: string;
  onSeek?: (seconds: number) => void;
  /** Stable anchor assigned to the chapter's root level-two heading. */
  headingId?: string;
  /** Video position represented by the chapter root heading. */
  headingSeconds?: number;
  /** Used for legacy screenshots whose filenames do not encode a timestamp. */
  fallbackSeconds?: number;
}

export function StudyMarkdown({ children, assetBaseUrl = "", onSeek, headingId, headingSeconds, fallbackSeconds }: StudyMarkdownProps) {
  const normalizedMarkdown = normalizeLatexDelimiters(children);

  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm, remarkMath]}
      rehypePlugins={[rehypeKatex]}
      components={{
        h2: ({ node: _node, children: headingChildren, ...props }) => <h2
          id={headingId || markdownHeadingSlug(textFromChildren(headingChildren))}
          data-video-seconds={typeof headingSeconds === "number" && Number.isFinite(headingSeconds) ? headingSeconds : undefined}
          {...props}
        >{headingChildren}</h2>,
        p: ({ node, children: paragraphChildren, ...props }) => {
          const hasImage = node?.children.some((child) => child.type === "element" && child.tagName === "img");
          return hasImage ? <div className="study-markdown-media-row">{paragraphChildren}</div> : <p {...props}>{paragraphChildren}</p>;
        },
        a: ({ node: _node, href = "", children: linkChildren, className: linkClassName, ...props }) => {
          const label = textFromChildren(linkChildren);
          const atSeconds = parseTimeAnchor(label) ?? parseTimeAnchor(href);
          if (onSeek && atSeconds !== null) {
            return <button className="study-markdown-time-link" type="button" onClick={() => onSeek(atSeconds)}><Play size={12} />{label || formatTime(atSeconds)}</button>;
          }
          const isInternalHeading = href.startsWith("#");
          const anchorClassName = [linkClassName, isInternalHeading ? "study-markdown-internal-link" : ""].filter(Boolean).join(" ") || undefined;
          return <a
            href={href}
            className={anchorClassName}
            target={href.startsWith("http") ? "_blank" : undefined}
            rel={href.startsWith("http") ? "noreferrer" : undefined}
            onClick={isInternalHeading ? (event) => {
              const target = document.getElementById(decodeHeadingHref(href));
              if (!target) return;
              event.preventDefault();
              // The note pane also updates video time while it scrolls. An
              // animated anchor jump would pass many intermediate screenshots
              // and let those markers overwrite the requested chapter time.
              target.scrollIntoView({ behavior: "auto", block: "start" });
              const targetSeconds = Number(target.dataset.videoSeconds);
              if (onSeek && Number.isFinite(targetSeconds) && targetSeconds >= 0) onSeek(targetSeconds);
            } : undefined}
            {...props}
          >{linkChildren}{href.startsWith("http") ? <ExternalLink size={11} aria-hidden="true" /> : null}</a>;
        },
        img: ({ node: _node, src = "", alt = "", ...props }) => {
          const resolvedSrc = resolveAssetUrl(src, assetBaseUrl);
          const imageSource = `${alt} ${resolvedSrc}`;
          // Prefer the timestamp encoded by BiliNote in the screenshot name. For
          // older/generated video screenshots without one, bind the image to
          // the current note/message position. Do not treat unrelated charts or
          // external illustrations as video anchors.
          const fallback = typeof fallbackSeconds === "number" && Number.isFinite(fallbackSeconds) ? fallbackSeconds : null;
          const isLikelyVideoScreenshot = /screenshot|截图|原图|frame-\d+/i.test(imageSource) || /\/static\/screenshots\//i.test(resolvedSrc);
          const videoSeconds = parseImageTimestamp(imageSource) ?? (isLikelyVideoScreenshot ? fallback : null);
          const timeLabel = videoSeconds === null ? "" : formatTime(videoSeconds);
          const handleImageSeek = () => {
            if (onSeek && videoSeconds !== null) onSeek(videoSeconds);
          };
          const handleImageKeyDown = (event: KeyboardEvent<HTMLImageElement>) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            handleImageSeek();
          };
          return <figure className={`study-markdown-figure ${videoSeconds === null ? "without-video-time" : ""}`}>
            <Zoom>
              <img
                className="study-markdown-image"
                src={resolvedSrc}
                alt={alt}
                loading="lazy"
                {...props}
                data-video-seconds={videoSeconds === null ? undefined : videoSeconds}
                title={videoSeconds === null ? undefined : `跳转到视频 ${timeLabel}`}
                tabIndex={onSeek && videoSeconds !== null ? 0 : undefined}
                onClick={handleImageSeek}
                onKeyDown={handleImageKeyDown}
              />
            </Zoom>
            {videoSeconds !== null ? <button className="study-markdown-image-time" type="button" onClick={handleImageSeek} disabled={!onSeek} aria-label={`跳转到视频时间 ${timeLabel}`}><Clock3 size={11} />{timeLabel}</button> : null}
          </figure>;
        },
        pre: ({ node: _node, children: preChildren }) => {
          const codeChild = Children.toArray(preChildren)[0];
          if (isValidElement<{ className?: string; children?: ReactNode }>(codeChild)) {
            const match = /language-([\w-]+)/.exec(codeChild.props.className || "");
            return <StudyCodeBlock language={match?.[1] || "text"} code={String(codeChild.props.children || "").replace(/\n$/, "")} />;
          }
          return <pre>{preChildren}</pre>;
        },
        code: ({ node: _node, className = "", children: codeChildren, ...props }) => <code className={className} {...props}>{codeChildren}</code>,
        table: ({ node: _node, children: tableChildren, ...props }) => <div className="markdown-table-scroll" role="region" aria-label="笔记表格" tabIndex={0}><table {...props}>{tableChildren}</table></div>,
        blockquote: ({ node: _node, children: quoteChildren, ...props }) => <blockquote className="study-markdown-quote" {...props}>{quoteChildren}</blockquote>,
      }}
    >
      {normalizedMarkdown}
    </ReactMarkdown>
  );
}

export function markdownHeadingSlug(rawTitle: string): string {
  const title = rawTitle
    .replace(/!?\[([^\]]*)\]\([^)]+\)/g, "$1")
    .replace(/<[^>]+>/g, "")
    .toLocaleLowerCase();
  const characters = Array.from(title, (character) => {
    if (/[\p{L}\p{N}]/u.test(character) || character === "-" || character === "_") return character;
    return /\s/u.test(character) ? " " : "";
  }).join("");
  return characters.trim().replace(/\s+/g, "-") || "section";
}

function decodeHeadingHref(href: string): string {
  const rawId = href.slice(1);
  try {
    return decodeURIComponent(rawId);
  } catch {
    return rawId;
  }
}

function StudyCodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);

  async function copyCode() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1_500);
  }

  return (
    <section className="study-markdown-code">
      <header><span>{language.toUpperCase()}</span><button type="button" onClick={() => void copyCode()}>{copied ? <Check size={12} /> : <Copy size={12} />}{copied ? "已复制" : "复制"}</button></header>
      <Suspense fallback={<pre className="study-markdown-code-fallback"><code>{code}</code></pre>}>
        <StudyCodeHighlighter language={language} code={code} />
      </Suspense>
    </section>
  );
}

function resolveAssetUrl(rawSrc: string, assetBaseUrl: string): string {
  const src = rawSrc.replace(/^undefined(?=\/)/, "");
  if (!src || /^(?:https?:|data:|blob:)/i.test(src) || !assetBaseUrl) return src;
  try {
    return new URL(src, `${assetBaseUrl.replace(/\/$/, "")}/`).toString();
  } catch {
    return src;
  }
}

function parseTimeAnchor(value: string): number | null {
  const match = value.match(/(?:原片\s*@\s*|Content-)?\[(?:(\d+):)?(\d{1,2}):(\d{2})\]|原片\s*@\s*(?:(\d+):)?(\d{1,2}):(\d{2})/i);
  if (!match) return null;
  const hours = Number(match[1] ?? match[4] ?? 0);
  const minutes = Number(match[2] ?? match[5] ?? 0);
  const seconds = Number(match[3] ?? match[6] ?? 0);
  return hours * 3600 + minutes * 60 + seconds;
}

function parseImageTimestamp(value: string): number | null {
  const screenshot = value.match(/screenshot_\d{3}_(\d{6})(?:\.[a-z0-9]+)?(?:[?#]|$)/i);
  if (screenshot) return Number(screenshot[1]);
  const labelled = value.match(/(?:Screenshot|原片)\s*[-@]?\s*\[?(?:(\d+):)?(\d{1,2}):(\d{2})\]?/i);
  if (!labelled) return null;
  return Number(labelled[1] || 0) * 3600 + Number(labelled[2]) * 60 + Number(labelled[3]);
}

function formatTime(value: number): string {
  const seconds = Math.max(0, Math.floor(value));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  return hours ? `${hours.toString().padStart(2, "0")}:${minutes.toString().padStart(2, "0")}:${remainder.toString().padStart(2, "0")}` : `${minutes.toString().padStart(2, "0")}:${remainder.toString().padStart(2, "0")}`;
}

function textFromChildren(children: ReactNode): string {
  return Children.toArray(children).map((child) => {
    if (typeof child === "string" || typeof child === "number") return String(child);
    if (isValidElement<{ children?: ReactNode }>(child)) return textFromChildren(child.props.children);
    return "";
  }).join("").trim();
}
