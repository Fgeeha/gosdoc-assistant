import { App, Card, Space, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import PromptEditor, { type Prompt } from "../PromptEditor";

// Системная часть промпта актуализации ИИ. Абзац, замечания и формат ответа задаются
// в коде: от них зависит правило «нет ссылки на замечание — нет правки».
export default function RevisePromptCard() {
  const { message } = App.useApp();
  const [prompt, setPrompt] = useState<Prompt | null>(null);
  const [draft, setDraft] = useState("");
  const fail = useCallback((e: Error) => message.error(e.message), [message]);

  const apply = useCallback((p: Prompt) => {
    setPrompt(p);
    setDraft(p.system);
  }, []);
  useEffect(() => {
    api<Prompt>("/admin/revise-prompt").then(apply).catch(fail);
  }, [apply, fail]);

  const send = (method: "PUT" | "DELETE", done: string) =>
    api<Prompt>("/admin/revise-prompt", method === "PUT" ? { method, json: { system: draft } } : { method })
      .then((p) => {
        apply(p);
        message.success(done);
      })
      .catch(fail);

  return (
    <Card
      title={
        <Space size={4}>
          Инструкция модели для актуализации документов
          {prompt?.custom && <Tag color="blue">изменён</Tag>}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary" style={{ maxWidth: 760 }}>
        Правила, по которым модель исправляет абзацы с замечаниями проверки. Действует для новых актуализаций вашей
        организации. Абзац, замечания и формат ответа модели задаются системой и здесь не меняются; правка без ссылки
        на замечание отбрасывается при любом тексте инструкции.
      </Typography.Paragraph>
      {prompt && <PromptEditor prompt={prompt} draft={draft} onDraft={setDraft} onSave={() => send("PUT", "Промпт сохранён")} onReset={() => send("DELETE", "Восстановлен стандартный промпт")} />}
    </Card>
  );
}
