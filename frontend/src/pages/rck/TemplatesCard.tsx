import { App, Button, Card, List, Space, Typography, Upload } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";

interface Template {
  type: string;
  name: string;
  file_name: string | null;
  variables: string[];
}

export default function TemplatesCard() {
  const { message } = App.useApp();
  const [items, setItems] = useState<Template[]>([]);
  const fail = useCallback((e: Error) => message.error(e.message), [message]);
  const load = useCallback(() => api<Template[]>("/rck/templates").then(setItems).catch(fail), [fail]);
  useEffect(() => {
    load();
  }, [load]);

  const upload = (type: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    api<{ id: number }>("/files", { method: "POST", body })
      .then((f) => api(`/rck/templates/${type}`, { method: "PUT", json: { file_id: f.id } }))
      .then(() => {
        message.success("Бланк загружен");
        load();
      })
      .catch(fail);
  };

  return (
    <Card title="Бланки документов РЦК (DOCX-шаблоны)">
      <Typography.Paragraph type="secondary" style={{ maxWidth: 760 }}>
        Без бланка документ собирается во встроенном оформлении. Текстовые разделы и списки — это перечни абзацев:
        выводите их циклом, например {"{% for p in works %}{{ p }}{% endfor %}"}. Таблицы — перечни строк:{" "}
        {"{% for r in measures %}{{ r.name }}{% endfor %}"}. Формы Excel и презентации свой бланк пока не поддерживают.
      </Typography.Paragraph>
      <List
        size="small"
        dataSource={items}
        renderItem={(t) => (
          <List.Item
            actions={[
              <Upload key="up" accept=".docx" showUploadList={false} customRequest={(o) => upload(t.type, o.file as File)}>
                <Button size="small">{t.file_name ? "Заменить" : "Загрузить"}</Button>
              </Upload>,
              ...(t.file_name
                ? [
                    <Button key="off" size="small" type="link" onClick={() => api(`/rck/templates/${t.type}`, { method: "DELETE" }).then(load).catch(fail)}>
                      Отключить
                    </Button>,
                  ]
                : []),
            ]}
          >
            <Space direction="vertical" size={0}>
              <span>
                {t.name}: {t.file_name ?? "встроенное оформление"}
              </span>
              <details>
                <summary>Переменные шаблона</summary>
                <Typography.Text type="secondary">{t.variables.join(", ")}</Typography.Text>
              </details>
            </Space>
          </List.Item>
        )}
      />
    </Card>
  );
}
