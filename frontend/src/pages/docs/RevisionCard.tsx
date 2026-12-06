// Актуализация ИИ: предложение модели по абзацам с замечаниями, «было/стало» по словам.
import { DownloadOutlined, RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Empty, Flex, Spin, Tag, theme, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../../api";

interface DiffOp {
  op: "equal" | "delete" | "insert";
  text: string;
}

interface Change {
  finding_id: number;
  explanation: string;
  norm: string;
  quote: string;
}

interface Item {
  paragraph: number;
  original: string;
  revised: string;
  diff: DiffOp[];
  changes: Change[];
}

interface Revision {
  id: number;
  status: "queued" | "running" | "done" | "failed";
  error: string | null;
  result: {
    items?: Item[];
    paragraphs_total?: number;
    dropped?: number;
    skipped?: number;
    unmatched?: number;
    model_name?: string;
    docx_file_id?: number;
  };
}

function Diff({ ops }: { ops: DiffOp[] }) {
  // Цвета из темы: сравнение читается и в тёмном режиме.
  const { token } = theme.useToken();
  const DEL = { background: token.colorErrorBg, color: token.colorErrorText, textDecoration: "line-through" };
  const INS = { background: token.colorSuccessBg, color: token.colorSuccessText, textDecoration: "underline" };
  return (
    <Typography.Paragraph style={{ marginBottom: 8 }}>
      {ops.map((o, n) =>
        o.op === "equal" ? (
          <span key={n}>{o.text}</span>
        ) : o.op === "delete" ? (
          <del key={n} style={DEL} title="удалено">
            {o.text}
          </del>
        ) : (
          <ins key={n} style={INS} title="добавлено">
            {o.text}
          </ins>
        ),
      )}
    </Typography.Paragraph>
  );
}

export default function RevisionCard({ jobId }: { jobId: string }) {
  const { message } = App.useApp();
  const [revision, setRevision] = useState<Revision | null>(null);

  const load = useCallback(
    () =>
      api<Revision>(`/docs-check/jobs/${jobId}/revision`)
        .then(setRevision)
        .catch((e: Error) => {
          if (e instanceof ApiError && e.status === 404) setRevision(null);
          else message.error(e.message);
        }),
    [jobId, message],
  );
  useEffect(() => {
    load();
  }, [load]);
  const pending = revision?.status === "queued" || revision?.status === "running";
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [pending, load]);

  const start = () =>
    api<Revision>(`/docs-check/jobs/${jobId}/revise`, { method: "POST" })
      .then(setRevision)
      .catch((e: Error) => message.error(e.message));

  const r = revision?.status === "done" ? revision.result : null;
  const items = r?.items ?? [];
  return (
    <Card
      title={
        <span>
          <RobotOutlined /> Актуализация ИИ
        </span>
      }
      extra={
        <Flex gap={8}>
          {r?.docx_file_id && (
            <Button icon={<DownloadOutlined />} href={`/api/files/${r.docx_file_id}/content`}>
              DOCX с исправлениями
            </Button>
          )}
          <Button type="primary" loading={pending} onClick={start}>
            {revision ? "Актуализировать заново" : "Актуализировать ИИ"}
          </Button>
        </Flex>
      }
    >
      <Typography.Paragraph type="secondary">
        Модель переписывает абзацы, по которым есть замечания (кроме отклонённых и «к сведению»). Каждая правка
        опирается на замечание и норму из отчёта, остальной текст сохраняется. Отметьте неверные замечания до
        запуска: учитываются отметки на момент нажатия.
      </Typography.Paragraph>
      {pending && (
        <Flex gap={8} align="center">
          <Spin size="small" /> Модель готовит предложение…
        </Flex>
      )}
      {revision?.status === "failed" && <Alert type="error" showIcon title={revision.error ?? "Сбой актуализации"} />}
      {r && (
        <Flex vertical gap={16}>
          <Typography.Text type="secondary">
            Абзацев с замечаниями: {r.paragraphs_total ?? 0}; предложено правок: {items.length}
            {r.dropped ? `; без обоснованной правки: ${r.dropped}` : ""}
            {r.skipped ? `; не обработано сверх лимита: ${r.skipped}` : ""}
            {r.unmatched ? `; замечаний без найденного абзаца: ${r.unmatched}` : ""}
            {r.model_name ? ` · модель ${r.model_name}` : ""}
          </Typography.Text>
          {!items.length && <Empty description="Модель не предложила обоснованных правок" />}
          {items.map((it) => (
            <Card key={it.paragraph} size="small" type="inner" title={`Абзац ${it.paragraph + 1}`}>
              <Diff ops={it.diff} />
              <Flex vertical gap={4}>
                {it.changes.map((c, n) => (
                  <Typography.Text key={n}>
                    <Tag color="green">правка</Tag>
                    {c.explanation}
                    {c.norm && <Typography.Text type="secondary"> — {c.norm}</Typography.Text>}
                  </Typography.Text>
                ))}
              </Flex>
              <details style={{ marginTop: 8 }}>
                <summary>Было / стало целиком</summary>
                <Typography.Paragraph type="secondary" style={{ marginTop: 8 }}>
                  Было: {it.original}
                </Typography.Paragraph>
                <Typography.Paragraph>Стало: {it.revised}</Typography.Paragraph>
              </details>
            </Card>
          ))}
        </Flex>
      )}
    </Card>
  );
}
