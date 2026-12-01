import { App, Button, Card, Input, Popconfirm, Space, Tabs, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";

interface LetterPrompt {
  type: string;
  name: string;
  default: string;
  system: string;
  custom: boolean;
  version: string;
}

// Системная часть промпта по типам писем: тон, стиль, запреты. Формат ответа модели
// задаётся в коде и здесь не правится.
export default function LetterPromptsCard() {
  const { message } = App.useApp();
  const [prompts, setPrompts] = useState<LetterPrompt[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const fail = useCallback((e: Error) => message.error(e.message), [message]);

  useEffect(() => {
    api<LetterPrompt[]>("/admin/letter-prompts")
      .then((items) => {
        setPrompts(items);
        setDrafts(Object.fromEntries(items.map((p) => [p.type, p.system])));
      })
      .catch(fail);
  }, [fail]);

  const apply = (p: LetterPrompt, msg: string) => {
    setPrompts((items) => items.map((x) => (x.type === p.type ? p : x)));
    setDrafts((d) => ({ ...d, [p.type]: p.system }));
    message.success(msg);
  };

  const save = (type: string) =>
    api<LetterPrompt>(`/admin/letter-prompts/${type}`, { method: "PUT", json: { system: drafts[type] ?? "" } })
      .then((p) => apply(p, "Промпт сохранён"))
      .catch(fail);

  const reset = (type: string) =>
    api<LetterPrompt>(`/admin/letter-prompts/${type}`, { method: "DELETE" })
      .then((p) => apply(p, "Восстановлен стандартный промпт"))
      .catch(fail);

  return (
    <Card title="Инструкция модели для писем">
      <Typography.Paragraph type="secondary" style={{ maxWidth: 760 }}>
        Задаёт тон и стиль черновиков, которые готовит модель. Действует для новых писем вашей организации.
        Формат ответа модели задан в системе и здесь не меняется. Проверьте результат в песочнице писем.
      </Typography.Paragraph>
      <Tabs
        items={prompts.map((p) => {
          const draft = drafts[p.type] ?? "";
          const dirty = draft !== p.system;
          return {
            key: p.type,
            label: (
              <Space size={4}>
                {p.name}
                {p.custom && <Tag color="blue">изменён</Tag>}
              </Space>
            ),
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Input.TextArea
                  autoSize={{ minRows: 6, maxRows: 20 }}
                  maxLength={8000}
                  showCount
                  value={draft}
                  onChange={(e) => setDrafts((d) => ({ ...d, [p.type]: e.target.value }))}
                />
                <Space wrap>
                  <Button type="primary" disabled={!dirty || !draft.trim()} onClick={() => save(p.type)}>
                    Сохранить
                  </Button>
                  <Button disabled={!dirty} onClick={() => setDrafts((d) => ({ ...d, [p.type]: p.system }))}>
                    Отменить правку
                  </Button>
                  <Popconfirm title="Вернуть стандартный промпт?" disabled={!p.custom} onConfirm={() => reset(p.type)}>
                    <Button danger disabled={!p.custom}>
                      Сбросить к стандартному
                    </Button>
                  </Popconfirm>
                  <Typography.Text type="secondary">версия: {p.version}</Typography.Text>
                </Space>
              </Space>
            ),
          };
        })}
      />
    </Card>
  );
}
