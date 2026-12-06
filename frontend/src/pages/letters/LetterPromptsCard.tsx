import { App, Card, Space, Tabs, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import PromptEditor, { type Prompt as LetterPrompt } from "../PromptEditor";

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
        items={prompts.map((p) => ({
          key: p.type,
          label: (
            <Space size={4}>
              {p.name}
              {p.custom && <Tag color="blue">изменён</Tag>}
            </Space>
          ),
          children: (
            <PromptEditor
              prompt={p}
              draft={drafts[p.type] ?? ""}
              onDraft={(text) => setDrafts((d) => ({ ...d, [p.type]: text }))}
              onSave={() => save(p.type)}
              onReset={() => reset(p.type)}
            />
          ),
        }))}
      />
    </Card>
  );
}
