import { CopyOutlined, DownloadOutlined, SaveOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, DatePicker, Empty, Flex, Form, Input, Row, Space, Spin, Tag, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api";
import { DaysLeftTag, fmtDate } from "./deadline";
import { downloadSandboxDocx } from "./download";
import type { Body, LetterDetail, Version } from "./types";

// Быстрый сценарий: обращение + позиция исполнителя → проект ответа на листе.
// Ничего не сохраняется, пока не нажато «Сохранить в письма».
// Ответ готовится как письмо типа citizen_reply (59-ФЗ): промпт и срок — по этому закону.

interface Draft {
  title: string;
  incomingDate: string | null; // дата регистрации, по которой посчитан срок
  meta: Version["meta"];
  checks: LetterDetail["checks"];
}

const SAMPLES = [
  {
    title: "Жалоба на состояние дороги",
    description:
      "Ремонт участка включён в план работ на II квартал текущего года, подрядчик определён. Сообщить ориентировочные сроки и телефон диспетчерской ЖКХ.",
    incoming_text:
      "Главе администрации г. о. Заречный\nот Петровой Марии Ивановны,\nпроживающей по адресу: г. Заречный, ул. Лесная, д. 14, кв. 27\n\nЗаявление\n\nУже третий год на участке ул. Лесная от дома 10 до дома 22 не проводится ремонт дорожного покрытия. После зимы образовались глубокие ямы, во дворе дома 14 весной стоит вода, пешеходам приходится обходить по проезжей части. Я неоднократно звонила в управляющую компанию, но мне отвечают, что дорога не их зона ответственности.\nПрошу сообщить, когда будет выполнен ремонт, и принять меры по организации водоотвода.\n\n12.03.2026 М. И. Петрова",
    addressee: "Петровой М.И.\nул. Лесная, д. 14, кв. 27,\nг. Заречный",
  },
  {
    title: "Запрос архивной справки о стаже",
    description:
      "Документы ликвидированного завода в архив поступили частично, приказы по личному составу за 1991–1994 годы имеются. Справка будет подготовлена, для выдачи нужна копия паспорта и трудовой книжки.",
    incoming_text:
      "Директору муниципального архива\nот Ковалёва Сергея Петровича, 1965 г. р.,\nтел. +7 900 000-00-00\n\nПрошу выдать архивную справку, подтверждающую мой стаж работы на Заречном механическом заводе в должности слесаря-ремонтника с 1991 по 1994 год. Завод ликвидирован, справка нужна для назначения пенсии.\n\n05.03.2026 С. П. Ковалёв",
    addressee: "Ковалёву С.П.",
  },
];

const toText = (b: Body) => [b.greeting, ...b.paragraphs, b.closing].filter(Boolean).join("\n\n");

// Лист — обычный текст: первая строка с «!» — обращение, остальное — абзацы через пустую строку.
const toBody = (text: string, title: string): Body => {
  const parts = text.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  const greeting = parts[0]?.endsWith("!") ? (parts.shift() as string) : "";
  return { title, greeting, paragraphs: parts, closing: "" };
};

export default function AppealReplyPage() {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const [form] = Form.useForm();
  const [file, setFile] = useState<{ id: number; name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [text, setText] = useState("");
  const [edited, setEdited] = useState(false);
  const incomingDate = Form.useWatch("incoming_date", form);

  const fail = (e: unknown) => message.error((e as Error).message);
  const requisites = () => {
    const v = form.getFieldsValue();
    return {
      type: "citizen_reply",
      addressee: v.addressee ?? "",
      requisites: {
        incoming_number: v.incoming_number ?? "",
        incoming_date: v.incoming_date ? v.incoming_date.format("YYYY-MM-DD") : null,
      },
    };
  };

  const generate = async () => {
    const v = form.getFieldsValue();
    if (!v.incoming_text?.trim() && !file) return void message.warning("Вставьте текст обращения или загрузите файл");
    setBusy(true);
    try {
      const base = requisites();
      const r = await api<{ body: Body } & Omit<Draft, "title" | "incomingDate">>("/letters/sandbox", {
        method: "POST",
        // Сервер берёт текст, а файл — только если текста нет; при загруженном файле источник — файл.
        json: { ...base, description: v.description ?? "", incoming_text: file ? "" : (v.incoming_text ?? ""), incoming_file_id: file?.id ?? null },
      });
      setDraft({ title: r.body.title, incomingDate: base.requisites.incoming_date, meta: r.meta, checks: r.checks });
      setText(toText(r.body));
      setEdited(false);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  // Повторная подготовка заменяет лист целиком — правки сотрудника без подтверждения не теряем.
  const onGenerate = () => {
    if (!edited) return void generate();
    modal.confirm({
      title: "Подготовить ответ заново?",
      content: "Ваши правки на листе будут заменены новым текстом.",
      okText: "Подготовить заново",
      cancelText: "Отмена",
      onOk: generate,
    });
  };

  const downloadDocx = () => {
    if (!draft) return;
    downloadSandboxDocx({ ...requisites(), body: toBody(text, draft.title) }, `Проект ответа ${dayjs().format("DD.MM HH-mm")}.docx`).catch(fail);
  };

  const save = async () => {
    if (!draft) return;
    setSaving(true);
    try {
      const letter = await api<LetterDetail>("/letters", {
        method: "POST",
        json: { ...requisites(), description: form.getFieldValue("description") ?? "", incoming_file_id: file?.id ?? null, body: toBody(text, draft.title) },
      });
      navigate(`/letters/${letter.id}`);
    } catch (e) {
      fail(e);
      setSaving(false);
    }
  };

  // Каждое вхождение — отдельный пропуск: одинаковые метки «[уточнить]» считаются все.
  const marks = text.match(/\[[^\]\n]+\]/g) ?? [];
  const markCounts = marks.reduce<Record<string, number>>((acc, m) => ({ ...acc, [m]: (acc[m] ?? 0) + 1 }), {});
  const deadlineStale = (incomingDate ? incomingDate.format("YYYY-MM-DD") : null) !== (draft?.incomingDate ?? null);

  return (
    <Row gutter={[24, 24]}>
      <Col xs={24} xl={11}>
        <Card title="Обращение">
          <Space wrap style={{ marginBottom: 16 }}>
            <Typography.Text type="secondary">Образцы:</Typography.Text>
            {SAMPLES.map(({ title, ...values }) => (
              <Button key={title} size="small" onClick={() => form.setFieldsValue(values)}>
                {title}
              </Button>
            ))}
          </Space>
          <Form form={form} layout="vertical">
            <Form.Item name="incoming_text" label="Текст входящего обращения" style={{ marginBottom: 8 }}>
              <Input.TextArea autoSize={{ minRows: 9, maxRows: 20 }} placeholder="Вставьте текст обращения" disabled={!!file} />
            </Form.Item>
            <Upload
              maxCount={1}
              accept=".docx,.pdf,.txt"
              onRemove={() => setFile(null)}
              customRequest={(opt) => {
                const f = opt.file as File;
                const body = new FormData();
                body.append("file", f);
                api<{ id: number }>("/files", { method: "POST", body })
                  .then((r) => {
                    setFile({ id: r.id, name: f.name });
                    opt.onSuccess?.(r);
                  })
                  .catch((e) => {
                    fail(e);
                    opt.onError?.(e);
                  });
              }}
            >
              <Button icon={<UploadOutlined />}>или загрузить файл (DOCX, PDF, TXT)</Button>
            </Upload>
            {file && <Typography.Text type="secondary">Ответ готовится по тексту файла; чтобы вернуться к вставленному тексту, удалите файл.</Typography.Text>}
            <Form.Item
              name="description"
              label="Позиция по существу"
              extra="Что ответить заявителю: принятые решения, сроки, куда обратиться. Модель не должна придумывать факты сверх этого."
              style={{ marginTop: 16 }}
            >
              <Input.TextArea autoSize={{ minRows: 4, maxRows: 12 }} />
            </Form.Item>
            <Form.Item name="addressee" label="Адресат (каждая строка — отдельной строкой реквизита)">
              <Input.TextArea rows={3} placeholder={"Петрову П.П.\nул. Садовая, д. 1, кв. 2,\nг. Энск, 123456"} />
            </Form.Item>
            <Space wrap align="start">
              <Form.Item name="incoming_number" label="Вх. номер">
                <Input style={{ width: 140 }} />
              </Form.Item>
              <Form.Item name="incoming_date" label="Дата регистрации" extra="От неё считается срок ответа">
                <DatePicker format="DD.MM.YYYY" />
              </Form.Item>
            </Space>
            <div>
              <Button type="primary" loading={busy} onClick={onGenerate}>
                {draft ? "Подготовить заново" : "Подготовить ответ"}
              </Button>
            </div>
          </Form>
        </Card>
      </Col>
      <Col xs={24} xl={13}>
        <Spin spinning={busy} description="Готовим проект ответа — это может занять около минуты">
          <Card title="Проект ответа">
            {!draft ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="Текст ответа появится здесь. Его можно отредактировать прямо на листе, скачать в Word или сохранить в письма."
              />
            ) : (
              <Flex vertical gap={12}>
                <Space wrap>
                  <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={save}>
                    Сохранить в письма
                  </Button>
                  <Button icon={<DownloadOutlined />} onClick={downloadDocx}>
                    Скачать DOCX
                  </Button>
                  <Button icon={<CopyOutlined />} onClick={() => navigator.clipboard.writeText(text).then(() => message.success("Скопировано"), fail)}>
                    Копировать
                  </Button>
                </Space>
                <Alert type="warning" showIcon title="Черновик: текст подготовлен автоматически и требует проверки сотрудником." />
                {draft.meta.fallback && <Alert type="error" showIcon title="Модель не вернула текст — показан шаблон структуры ответа." />}
                {marks.length > 0 && (
                  <Alert
                    type="info"
                    showIcon
                    title={`Осталось заполнить: ${marks.length}`}
                    description={
                      <Space wrap size={4}>
                        {Object.entries(markCounts).map(([m, n]) => (
                          <Tag key={m}>{n > 1 ? `${m} × ${n}` : m}</Tag>
                        ))}
                      </Space>
                    }
                  />
                )}
                <Typography.Text type="secondary">{draft.title}</Typography.Text>
                <Input.TextArea
                  aria-label="Текст проекта ответа"
                  value={text}
                  onChange={(e) => {
                    setText(e.target.value);
                    setEdited(true);
                  }}
                  autoSize={{ minRows: 14 }}
                  style={{ fontFamily: '"Times New Roman", Times, serif', fontSize: 17, lineHeight: 1.5, padding: "32px 40px" }}
                />
                <Typography.Text type="secondary">
                  Абзацы разделяются пустой строкой. Дату, номер, адресата и подпись в документ подставит система.
                </Typography.Text>
                {deadlineStale ? (
                  <Typography.Text type="secondary">Дата регистрации изменена — срок ответа будет посчитан при сохранении в письма.</Typography.Text>
                ) : (
                  draft.checks.deadline && (
                    <div>
                      Срок ответа: <b>{fmtDate(draft.checks.deadline)}</b> <DaysLeftTag days={draft.checks.days_left} />
                    </div>
                  )
                )}
              </Flex>
            )}
          </Card>
        </Spin>
      </Col>
    </Row>
  );
}
