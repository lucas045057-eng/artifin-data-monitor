import { Fragment, useEffect, useState, type ReactNode } from "react";
import { parseFeishuCard } from "../api";
import type { FeishuCardElement } from "../types";

interface FeishuCardModalProps {
  open: boolean;
  title: string;
  payload: Record<string, unknown>;
  onClose: () => void;
}

type ModalTab = "preview" | "json";

function isSafeHttpUrl(url: string): boolean {
  return url.startsWith("https://") || url.startsWith("http://");
}

function renderInlineMarkdown(line: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern =
    /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|<font\s+color=['"]?([a-zA-Z]+)['"]?>([^<]+)<\/font>/g;

  let cursor = 0;
  let keyIdx = 0;
  let match: RegExpExecArray | null = pattern.exec(line);
  while (match !== null) {
    if (match.index > cursor) {
      nodes.push(
        <Fragment key={keyIdx++}>{line.slice(cursor, match.index)}</Fragment>
      );
    }

    const boldText = match[1];
    const codeText = match[2];
    const linkLabel = match[3];
    const linkHref = match[4];
    const fontColor = match[5];
    const fontText = match[6];

    if (boldText !== undefined) {
      nodes.push(<strong key={keyIdx++}>{boldText}</strong>);
    } else if (codeText !== undefined) {
      nodes.push(
        <code key={keyIdx++} className="feishu-code num">
          {codeText}
        </code>
      );
    } else if (linkLabel !== undefined && linkHref !== undefined) {
      nodes.push(
        <a
          key={keyIdx++}
          href={linkHref}
          target="_blank"
          rel="noopener noreferrer"
          className="feishu-link"
        >
          {linkLabel}
        </a>
      );
    } else if (fontColor !== undefined && fontText !== undefined) {
      const toneClass =
        fontColor === "red"
          ? "text-failed"
          : fontColor === "green"
            ? "text-ok"
            : fontColor === "orange" || fontColor === "yellow"
              ? "text-degraded"
              : "";
      nodes.push(
        <span key={keyIdx++} className={toneClass}>
          {fontText}
        </span>
      );
    }

    cursor = match.index + match[0].length;
    match = pattern.exec(line);
  }

  if (cursor < line.length) {
    nodes.push(<Fragment key={keyIdx++}>{line.slice(cursor)}</Fragment>);
  }
  return nodes;
}

function FeishuMarkdown({ content }: { content: string }) {
  const lines = content.split(/\r?\n/);
  return (
    <div className="feishu-md">
      {lines.map((line, idx) => (
        <div key={idx} className="feishu-md-line">
          {line.trim().length > 0 ? renderInlineMarkdown(line) : "\u00A0"}
        </div>
      ))}
    </div>
  );
}

function renderCardElement(element: FeishuCardElement, index: number) {
  switch (element.kind) {
    case "hr":
      return <hr key={index} className="feishu-hr" />;
    case "markdown":
      return <FeishuMarkdown key={index} content={element.content} />;
    case "div":
      return (
        <div key={index} className="feishu-div">
          {element.content && <FeishuMarkdown content={element.content} />}
          {element.fields.length > 0 && (
            <div className="feishu-fields">
              {element.fields.map((field, fIdx) => (
                <div
                  key={fIdx}
                  className={`feishu-field ${field.isShort ? "is-short" : "is-wide"}`}
                >
                  <FeishuMarkdown content={field.content} />
                </div>
              ))}
            </div>
          )}
        </div>
      );
    case "note":
      return (
        <div key={index} className="feishu-note">
          {element.items.map((item, nIdx) => (
            <span key={nIdx}>{renderInlineMarkdown(item)}</span>
          ))}
        </div>
      );
    case "actions":
      return (
        <div key={index} className="feishu-actions">
          {element.buttons.map((btn, bIdx) =>
            btn.url && isSafeHttpUrl(btn.url) ? (
              <a
                key={bIdx}
                href={btn.url}
                target="_blank"
                rel="noopener noreferrer"
                className={`feishu-btn feishu-btn-${btn.style}`}
              >
                {btn.label}
              </a>
            ) : (
              <span
                key={bIdx}
                className={`feishu-btn feishu-btn-${btn.style}`}
              >
                {btn.label}
              </span>
            )
          )}
        </div>
      );
    default: {
      const _exhaustive: never = element;
      return _exhaustive;
    }
  }
}

export function FeishuCardModal({
  open,
  title,
  payload,
  onClose,
}: FeishuCardModalProps) {
  const [tab, setTab] = useState<ModalTab>("preview");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    setTab("preview");
    setCopied(false);

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function onKeyDown(ev: KeyboardEvent) {
      if (ev.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  if (!open) return null;

  const model = parseFeishuCard(payload, title);
  const rawJson = JSON.stringify(payload, null, 2);

  async function handleCopyJson() {
    try {
      await navigator.clipboard.writeText(rawJson);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="飞书告警卡片预览"
      onClick={onClose}
    >
      <div
        className="modal-sheet"
        onClick={(ev) => ev.stopPropagation()}
      >
        <div className="sheet-grabber" aria-hidden="true" />
        <div className="modal-header">
          <div className="modal-title-group">
            <h3 className="modal-title">飞书交互卡片预览</h3>
            <div className="modal-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={tab === "preview"}
                className={`modal-tab ${tab === "preview" ? "is-active" : ""}`}
                onClick={() => setTab("preview")}
              >
                卡片预览
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "json"}
                className={`modal-tab ${tab === "json" ? "is-active" : ""}`}
                onClick={() => setTab("json")}
              >
                原始 JSON
              </button>
            </div>
          </div>
          <button
            type="button"
            className="modal-close"
            onClick={onClose}
            aria-label="关闭预览"
          >
            ×
          </button>
        </div>

        <div className="modal-body">
          {tab === "preview" ? (
            <div className="feishu-stage">
              <div className="feishu-card">
                <div className={`feishu-card-header feishu-tone-${model.tone}`}>
                  <div className="feishu-card-title">{model.title}</div>
                  {model.subtitle && (
                    <div className="feishu-card-subtitle">{model.subtitle}</div>
                  )}
                </div>
                <div className="feishu-card-body">
                  {model.elements.length > 0 ? (
                    model.elements.map((el, idx) => renderCardElement(el, idx))
                  ) : (
                    <div className="empty-box">
                      该告警未附带标准飞书卡片内容，可切换至“原始 JSON”查看负载。
                    </div>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <div className="json-view">
              <div className="json-toolbar">
                <span className="metric-key">card_payload</span>
                <button
                  type="button"
                  className="filter-pill"
                  onClick={handleCopyJson}
                >
                  {copied ? "已复制 JSON" : "复制 JSON"}
                </button>
              </div>
              <pre className="json-pre num">{rawJson}</pre>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
