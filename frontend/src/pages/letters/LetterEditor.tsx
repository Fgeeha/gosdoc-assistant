import { ArrowLeftOutlined, DownloadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, DatePicker, Flex, Form, Input, List, Row, Segmented, Select, Skeleton, Space, Switch, Tag, theme, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { Link, useBlocker, useParams } from "react-router-dom";
import { api, type Me } from "../../api";
import { DaysLeftTag, fmtDate } from "./deadline";
import { downloadFile } from "./download";
import LetterPreview, { type PreviewValues } from "./LetterPreview";
import type { Blank, LetterDetail, Version } from "./types";

export default function LetterEditor({ me }: { me: Me }) {
  const { id } = useParams();
  const { message, modal } = App.useApp();
  const { token } = theme.useToken();
  const [letter, setLetter] = useState<LetterDetail | null>(null);
  const [blanks, setBlanks] = useState<Blank[]>([]);
  const [pdfJob, setPdfJob] = useState<number | null>(null);
  const [dirty, setDirty] = useState(false);
  const [view, setView] = useState<"edit" | "preview">("edit");
  const [form] = Form.useForm();
  const values = Form.useWatch([], form) as PreviewValues | undefined;

  const fill = useCallback(
    (l: LetterDetail) => {
      setLetter(l);
      const body = l.versions[l.versions.length - 1].body;
      form.setFieldsValue({
        ...body,
        paragraphs: body.paragraphs.join("\n\n"),
        addressee: l.addressee,
        executor: l.executor,
        outgoing_number: l.outgoing_number ?? "",
        date: l.date ? dayjs(l.date) : null,
        blank_id: l.blank_id,
        ...l.requisites,
        incoming_date: l.requisites.incoming_date ? dayjs(l.requisites.incoming_date) : null,
        attachments: (l.requisites.attachments ?? []).join("\n"),
      });
      setDirty(false);
    },
    [form],
  );

  useEffect(() => {
    api<LetterDetail>(`/letters/${id}`).then(fill).catch((e) => message.error(e.message));
    api<Blank[]>("/letter-blanks").then(setBlanks).catch(() => setBlanks([]));
  }, [id, fill, message]);

  // PDF собирается воркером — опрашиваем задачу до завершения. Форму не трогаем: в ней могут быть новые правки.
  useEffect(() => {
    if (!pdfJob) return;
    let checking = false; // медленный ответ не должен наложиться на следующий опрос и скачать PDF дважды
    const t = setInterval(async () => {
      if (checking) return;
      checking = true;
      try {
        const job = await api<{ status: string; error: string | null }>(`/letters/jobs/${pdfJob}`);
        if (job.status !== "done" && job.status !== "failed") return;
        clearInterval(t);
        setPdfJob(null);
        if (job.status === "failed") return void message.error(job.error ?? "Ошибка конвертации");
        const l = await api<LetterDetail>(`/letters/${id}`);
        setLetter(l);
        const pdf = l.versions[l.versions.length - 1].pdf_file_id;
        if (pdf) downloadFile(pdf);
      } catch (e) {
        clearInterval(t);
        setPdfJob(null);
        message.error((e as Error).message);
      } finally {
        checking = false;
      }
    }, 2000);
    return () => clearInterval(t);
  }, [pdfJob, id, message]);

  // Несохранённые правки: переход внутри приложения и закрытие вкладки.
  const blocker = useBlocker(dirty);
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    modal.confirm({
      title: "Есть несохранённые правки",
      content: "Если уйти со страницы, они будут потеряны.",
      okText: "Уйти без сохранения",
      cancelText: "Остаться",
      onOk: () => blocker.proceed(),
      onCancel: () => blocker.reset(),
    });
  }, [blocker, modal]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!letter) return <Skeleton active />;
  const current = letter.versions[letter.versions.length - 1];
  const locked = letter.status === "approved";
  const lines = (s?: string) => (s ?? "").split("\n").map((x) => x.trim()).filter(Boolean);

  const save = async (): Promise<LetterDetail | null> => {
    const v = form.getFieldsValue();
    try {
      const l = await api<LetterDetail>(`/letters/${letter.id}`, {
        method: "PUT",
        json: {
          body: {
            title: v.title ?? "",
            greeting: v.greeting ?? "",
            closing: v.closing ?? "",
            paragraphs: (v.paragraphs ?? "").split(/\n\s*\n/).map((p: string) => p.trim()).filter(Boolean),
          },
          addressee: v.addressee ?? "",
          executor: v.executor ?? "",
          outgoing_number: v.outgoing_number ?? "",
          date: v.date ? v.date.format("YYYY-MM-DD") : null,
          blank_id: v.blank_id ?? null,
          requisites: {
            incoming_number: v.incoming_number ?? "",
            incoming_date: v.incoming_date ? v.incoming_date.format("YYYY-MM-DD") : null,
            extended: !!v.extended,
            attachments: lines(v.attachments),
            signer_position: v.signer_position ?? "",
            signer_name: v.signer_name ?? "",
            executor_phone: v.executor_phone ?? "",
          },
        },
      });
      fill(l);
      message.success(`Сохранена версия ${l.versions.length}`);
      return l;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    }
  };

  // Файл собирается из сохранённой версии, поэтому правки сначала сохраняются.
  const action = async (kind: "docx" | "pdf" | "approve") => {
    // Утверждается версия, которую руководитель видит; после сохранения — новая.
    let version = current.version;
    if (dirty) {
      const saved = await save();
      if (!saved) return;
      version = saved.versions[saved.versions.length - 1].version;
    }
    try {
      if (kind === "pdf") {
        const r = await api<{ job_id: number }>(`/letters/${letter.id}/pdf`, { method: "POST" });
        setPdfJob(r.job_id);
      } else if (kind === "approve") {
        fill(
          await api<LetterDetail>(`/letters/${letter.id}/approve`, {
            method: "POST",
            json: { version },
          }),
        );
      } else {
        const v = await api<Version>(`/letters/${letter.id}/docx`, { method: "POST" });
        if (v.docx_file_id) downloadFile(v.docx_file_id);
        setLetter(await api<LetterDetail>(`/letters/${letter.id}`));
      }
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const { checks } = letter;
  return (
    <Flex vertical gap={16}>
      <Link to="/letters">
        <ArrowLeftOutlined /> К списку писем
      </Link>
      <Flex className="letter-toolbar" justify="space-between" align="center" gap={16} wrap style={{ position: "sticky", top: 0, zIndex: 10, background: token.colorBgLayout, padding: "8px 0" }}>
        <Space wrap>
          <Typography.Title level={4} style={{ margin: 0 }}>
            Письмо № {letter.id}
          </Typography.Title>
          {letter.is_draft ? <Tag color="orange">черновик</Tag> : <Tag color="green">утверждено</Tag>}
          {dirty && <Tag color="blue">есть несохранённые правки</Tag>}
        </Space>
        <Space wrap>
          <Button type="primary" disabled={locked || !dirty} onClick={save}>
            Сохранить новую версию
          </Button>
          <Button icon={<DownloadOutlined />} onClick={() => action("docx")}>
            DOCX
          </Button>
          <Button icon={<DownloadOutlined />} loading={!!pdfJob} onClick={() => action("pdf")}>
            PDF
          </Button>
          {me.roles.includes("manager") && letter.is_draft && <Button onClick={() => action("approve")}>Утвердить</Button>}
        </Space>
      </Flex>
      <Row gutter={24}>
        <Col xs={24} lg={16}>
          {letter.is_draft && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              title="Черновик. Текст подготовлен автоматически и требует проверки исполнителем и утверждения руководителем."
            />
          )}
          <Segmented
            style={{ marginBottom: 16 }}
            value={view}
            onChange={setView}
            options={[
              { value: "edit", label: "Редактирование" },
              { value: "preview", label: "Просмотр" },
            ]}
          />
          {view === "preview" && <LetterPreview values={values ?? {}} />}
          {/* Форма остаётся смонтированной: предпросмотр читает её значения. */}
          <Form form={form} layout="vertical" disabled={locked} onValuesChange={() => setDirty(true)} style={{ display: view === "edit" ? undefined : "none" }}>
            <Card title="Реквизиты" size="small">
              <Space wrap align="start">
                <Form.Item name="outgoing_number" label="Исх. номер">
                  <Input style={{ width: 160 }} />
                </Form.Item>
                <Form.Item name="date" label="Дата">
                  <DatePicker format="DD.MM.YYYY" />
                </Form.Item>
                <Form.Item name="incoming_number" label="На №">
                  <Input style={{ width: 120 }} />
                </Form.Item>
                <Form.Item name="incoming_date" label="от">
                  <DatePicker format="DD.MM.YYYY" />
                </Form.Item>
                {letter.type === "citizen_reply" && (
                  <Form.Item name="extended" label="Срок продлён" valuePropName="checked">
                    <Switch />
                  </Form.Item>
                )}
                <Form.Item name="blank_id" label="Бланк">
                  <Select allowClear style={{ width: 220 }} placeholder="встроенный по ГОСТ" options={blanks.map((b) => ({ value: b.id, label: b.name }))} />
                </Form.Item>
              </Space>
              <Form.Item name="addressee" label="Адресат">
                <Input.TextArea rows={3} />
              </Form.Item>
            </Card>
            <Card title="Текст" size="small" style={{ marginTop: 16 }}>
              <Form.Item name="title" label="Заголовок к тексту">
                <Input />
              </Form.Item>
              <Form.Item name="greeting" label="Обращение">
                <Input />
              </Form.Item>
              <Form.Item name="paragraphs" label="Текст (абзацы разделяются пустой строкой)">
                <Input.TextArea autoSize={{ minRows: 10, maxRows: 30 }} />
              </Form.Item>
              <Form.Item name="closing" label="Заключительный абзац">
                <Input.TextArea rows={2} />
              </Form.Item>
              <Form.Item name="attachments" label="Приложения (каждое с новой строки, «план на 2 л. в 1 экз.»)">
                <Input.TextArea rows={2} />
              </Form.Item>
            </Card>
            <Card title="Подпись и исполнитель" size="small" style={{ marginTop: 16 }}>
              <Space wrap>
                <Form.Item name="signer_position" label="Должность" extra="Пусто — из настроек организации">
                  <Input style={{ width: 260 }} />
                </Form.Item>
                <Form.Item name="signer_name" label="Расшифровка подписи" extra="«И.О. Фамилия»">
                  <Input style={{ width: 200 }} />
                </Form.Item>
                <Form.Item name="executor" label="Исполнитель">
                  <Input style={{ width: 240 }} />
                </Form.Item>
                <Form.Item name="executor_phone" label="Телефон">
                  <Input style={{ width: 160 }} />
                </Form.Item>
              </Space>
            </Card>
          </Form>
        </Col>
        <Col xs={24} lg={8}>
          <Card title="Проверки" size="small">
            <Typography.Paragraph>
              Срок ответа: <b>{fmtDate(checks.deadline)}</b> <DaysLeftTag days={checks.days_left} />
            </Typography.Paragraph>
            {checks.number_ok === false && <Alert type="error" title="Исходящий номер не соответствует маске организации" />}
            <List
              size="small"
              header="Стиль"
              locale={{ emptyText: "Замечаний нет" }}
              dataSource={checks.style}
              renderItem={(s) => <List.Item>{s.message}</List.Item>}
            />
            <Typography.Text type="secondary">Ссылки на НПА в тексте будут проверяться модулем проверки документов.</Typography.Text>
          </Card>
          <Card title="Версии" size="small" style={{ marginTop: 16 }}>
            <List
              size="small"
              dataSource={[...letter.versions].reverse()}
              renderItem={(v) => (
                <List.Item>
                  <Flex vertical>
                    <span>
                      v{v.version} · {dayjs(v.created_at).format("DD.MM HH:mm")} ·{" "}
                      {v.author_id === null ? <Tag color="orange">черновик модели</Tag> : v.author_id === me.id ? "вы" : (v.author_name ?? "сотрудник")}
                      {/* Текст готовила модель, сотрудник правил его на листе «Ответа на обращение». */}
                      {v.meta.source === "ready_text" && <Tag color="orange" style={{ marginInlineStart: 8 }}>из «Ответа на обращение»</Tag>}
                    </span>
                    <Space>
                      {v.docx_file_id && <a href={`/api/files/${v.docx_file_id}/content`}>DOCX</a>}
                      {v.pdf_file_id && <a href={`/api/files/${v.pdf_file_id}/content`}>PDF</a>}
                      {v.id === current.id ? <Tag>текущая</Tag> : null}
                    </Space>
                  </Flex>
                </List.Item>
              )}
            />
          </Card>
        </Col>
      </Row>
    </Flex>
  );
}
