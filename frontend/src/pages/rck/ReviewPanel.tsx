// Правая колонка документа: пробелы, чек-лист, источники, версии.
import { Alert, Button, Card, Flex, Tag, Typography } from "antd";
import dayjs from "dayjs";
import type { CheckResult, DocType, RckDocument, RckVersion } from "./types";

const RESULT: Record<CheckResult, { text: string; color: string }> = {
  yes: { text: "выполнено", color: "green" },
  no: { text: "не выполнено", color: "red" },
  unclear: { text: "не определено", color: "orange" },
  unconfirmed: { text: "не подтверждено", color: "orange" },
};
const rule = (ok: boolean | null) => (ok === null ? RESULT.unclear : ok ? RESULT.yes : RESULT.no);

const SOURCES = [
  { kind: "methodical", title: "Методические рекомендации ФЦК", empty: "Методические рекомендации не загружены" },
  { kind: "commission_report", title: "Рекомендации сертификационных комиссий", empty: "Заключения комиссий не загружены" },
] as const;

interface Props {
  doc: RckDocument;
  type: DocType;
  /** Подставить в форму текст прежней версии; нет — документ только для чтения. */
  onRestore?: (v: RckVersion) => void;
}

export default function ReviewPanel({ doc, type, onRestore }: Props) {
  const { review } = doc;
  const last = doc.versions[doc.versions.length - 1];
  const answers = Object.fromEntries((last?.checks.items ?? []).map((i) => [i.id, i]));
  return (
    <Flex vertical gap={16}>
      <Card title="Пробелы и рекомендации" size="small">
        {review.recommendations.length ? (
          <ul style={{ margin: 0, paddingInlineStart: 20 }}>
            {review.recommendations.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        ) : (
          <Typography.Text type="secondary">Не выявлены</Typography.Text>
        )}
      </Card>

      <Card title="Чек-лист" size="small">
        <Flex vertical gap={12}>
          {review.rules.map((r) => (
            <Flex key={r.id} justify="space-between" align="start" gap={12}>
              <span>{r.text}</span>
              <Tag color={rule(r.ok).color}>{rule(r.ok).text}</Tag>
            </Flex>
          ))}
          {type.checklist.map((item) => {
            const a = answers[item.id];
            return (
              <div key={item.id}>
                <Flex justify="space-between" align="start" gap={12}>
                  <span>{item.text}</span>
                  {a ? <Tag color={RESULT[a.result].color}>{RESULT[a.result].text}</Tag> : <Tag>не проверялось</Tag>}
                </Flex>
                {a && (a.quote || a.comment) && (
                  <Typography.Text type="secondary">{a.quote ? `«${a.quote}»` : a.comment}</Typography.Text>
                )}
              </div>
            );
          })}
          {last?.checks.truncated && <Alert type="warning" showIcon title="Документ длинный: моделью проверена только его первая часть" />}
        </Flex>
      </Card>

      <Card title="Источники" size="small">
        <Flex vertical gap={12}>
          {SOURCES.map((s) => {
            const found = (last?.meta.sources ?? []).filter((x) => x.kind === s.kind);
            return (
              <div key={s.kind}>
                <Typography.Text strong>{s.title}</Typography.Text>
                {found.map((x) => (
                  <Typography.Paragraph key={x.norm + x.quote} style={{ margin: "4px 0 0" }}>
                    {x.norm}: <Typography.Text type="secondary">«{x.quote}»</Typography.Text>
                  </Typography.Paragraph>
                ))}
                {!found.length && (
                  <Typography.Paragraph type="secondary" style={{ margin: "4px 0 0" }}>
                    {doc.materials[s.kind] ? "Подтверждённых цитатой ссылок нет" : s.empty}
                  </Typography.Paragraph>
                )}
              </div>
            );
          })}
          {last?.meta.sources_version && (
            <Typography.Text type="secondary">
              Источники подобраны для версии {last.meta.sources_version}; позже текст правил сотрудник.
            </Typography.Text>
          )}
        </Flex>
      </Card>

      {doc.versions.length > 0 && (
        <Card title="Версии" size="small">
          <Flex vertical gap={8}>
            {[...doc.versions].reverse().map((v) => (
              <span key={v.version}>
                v{v.version} · {dayjs(v.created_at).format("DD.MM HH:mm")} · {v.author_name ?? <Tag color="orange">черновик модели</Tag>}
                {onRestore && v !== last && (
                  <Button type="link" size="small" onClick={() => onRestore(v)}>
                    вернуть текст
                  </Button>
                )}
              </span>
            ))}
          </Flex>
        </Card>
      )}
    </Flex>
  );
}
