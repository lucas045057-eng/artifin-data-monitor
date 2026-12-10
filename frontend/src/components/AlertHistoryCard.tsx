import { useState } from "react";
import { testFeishuAlert } from "../api";
import {
  MARKET_LABEL,
  PROBE_TYPE_LABEL,
  SEVERITY_LABEL,
  formatTimestamp,
} from "../format";
import type { AlertRecord, TestFeishuResponse } from "../types";

interface AlertHistoryCardProps {
  alerts: AlertRecord[];
  feishuConfigured: boolean;
  onPreviewCard: (title: string, payload: Record<string, unknown>) => void;
}

type TestActionState =
  | { kind: "idle" }
  | { kind: "submitting" }
  | { kind: "done"; response: TestFeishuResponse }
  | { kind: "error"; message: string };

export function AlertHistoryCard({
  alerts,
  feishuConfigured,
  onPreviewCard,
}: AlertHistoryCardProps) {
  const [testState, setTestState] = useState<TestActionState>({ kind: "idle" });

  const firingCount = alerts.filter((a) => a.status === "firing").length;

  async function handleTestFeishu() {
    setTestState({ kind: "submitting" });
    try {
      const res = await testFeishuAlert(false);
      setTestState({ kind: "done", response: res });
      if (res.dry_run && Object.keys(res.card_payload).length > 0) {
        onPreviewCard("飞书测试告警卡片（Dry-Run 预览）", res.card_payload);
      }
    } catch (err: unknown) {
      setTestState({
        kind: "error",
        message: err instanceof Error ? err.message : "测试飞书告警失败",
      });
    }
  }

  return (
    <section className="panel" aria-labelledby="alert-section-title">
      <div className="panel-header">
        <div>
          <h3 id="alert-section-title" className="panel-title">
            告警历史与飞书推送
            {firingCount > 0 && (
              <span className="count-badge badge-danger mono num">
                {firingCount} 活跃
              </span>
            )}
          </h3>
          <p className="panel-subtitle">
            {feishuConfigured
              ? "异常触发后自动推送飞书交互卡片，支持随时验证通道"
              : "未配置 Webhook 时支持预览飞书告警卡片（Dry-Run）"}
          </p>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          disabled={testState.kind === "submitting"}
          onClick={handleTestFeishu}
        >
          {testState.kind === "submitting" ? "发送测试中..." : "测试飞书告警"}
        </button>
      </div>

      <div className="panel-body">
        {testState.kind === "error" && (
          <div className="test-result-banner result-failed" role="alert">
            <div className="test-result-text">{testState.message}</div>
          </div>
        )}

        {testState.kind === "done" && (
          <div
            className={`test-result-banner ${
              testState.response.sent
                ? "result-ok"
                : testState.response.error
                  ? "result-failed"
                  : "result-degraded"
            }`}
            role="status"
          >
            <div className="test-result-text">
              {testState.response.sent
                ? "测试告警已成功发送至飞书群机器人。"
                : testState.response.error
                  ? `飞书发送失败：${testState.response.error}`
                  : testState.response.dry_run
                    ? "未配置飞书 Webhook，已完成 Dry-Run 演练并生成卡片负载。"
                    : "已生成飞书测试卡片负载。"}
            </div>
            <button
              type="button"
              className="btn btn-ghost-sm"
              onClick={() =>
                onPreviewCard(
                  "飞书测试告警卡片",
                  testState.response.card_payload
                )
              }
            >
              预览测试卡片
            </button>
          </div>
        )}

        {alerts.length === 0 ? (
          <div className="empty-box">暂无告警记录，当前监测状态平稳</div>
        ) : (
          <div className="alert-timeline">
            {alerts.map((alert) => {
              const hasPayload = Object.keys(alert.card_payload).length > 0;
              return (
                <article
                  key={alert.id}
                  className={`alert-card severity-border-${alert.severity}`}
                >
                  <div className="alert-head">
                    <div className="alert-tags">
                      <span
                        className={`severity-pill severity-${alert.severity}`}
                      >
                        {SEVERITY_LABEL[alert.severity]}
                      </span>
                      <span
                        className={`tag ${
                          alert.status === "firing" ? "tag-failed" : "tag-ok"
                        }`}
                      >
                        {alert.status === "firing" ? "告警中" : "已恢复"}
                      </span>
                      <span className="tag tag-neutral">
                        {PROBE_TYPE_LABEL[alert.probe_type]}
                      </span>
                      {alert.market && (
                        <span className="market-chip">
                          {MARKET_LABEL[alert.market]}
                        </span>
                      )}
                    </div>
                    <time className="alert-time mono num">
                      {formatTimestamp(alert.created_at)}
                    </time>
                  </div>

                  <h4 className="alert-title">{alert.title}</h4>
                  <p className="alert-summary">{alert.summary}</p>

                  {alert.issues.length > 0 && (
                    <div className="issue-tag-row">
                      {alert.issues.map((issue, idx) => (
                        <span key={idx} className="issue-chip">
                          {issue}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="alert-footer">
                    <div className="feishu-delivery-status">
                      {alert.feishu_sent ? (
                        <span className="delivery-ok">已推送飞书</span>
                      ) : alert.feishu_error ? (
                        <span className="delivery-failed">
                          推送失败: {alert.feishu_error}
                        </span>
                      ) : (
                        <span className="delivery-local">未推送（本地留档）</span>
                      )}
                    </div>

                    <button
                      type="button"
                      className="btn btn-ghost-sm"
                      disabled={!hasPayload}
                      onClick={() =>
                        onPreviewCard(alert.title, alert.card_payload)
                      }
                    >
                      预览飞书卡片
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
