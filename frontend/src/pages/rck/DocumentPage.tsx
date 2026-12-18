import { ArrowLeftOutlined, DownloadOutlined, RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, DatePicker, Descriptions, Flex, Form, Input, Row, Select, Skeleton, Space, Tag, theme, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api";
import ReviewPanel from "./ReviewPanel";
import TableField from "./TableField";
import { asRows, toLines, type DocType, type Field, type RckDocument, type RckVersion, type Row as Cells, type Value } from "./types";
import { useUnsavedWarning } from "./useUnsavedWarning";

type Values = { number?: string; date?: Dayjs | null; notes?: string; fields?: Record<string, string | Dayjs | Cells[] | null>; body?: Record<string, string> };

const paragraphs = (s?: string) => (s ?? "").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);

export default function DocumentPage() {
  const { id } = useParams();
  const { message } = App.useApp();
  const { token } = theme.useToken();
  const [doc, setDoc] = useState<RckDocument | null>(null);
  const [type, setType] = useState<DocType | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm<Values>();
  const fail = useCallback((e: Error) => message.error(e.message), [message]);

  const fill = useCallback(
    (d: RckDocument, t: DocType) => {
      setDoc(d);
      setType(t);
      const fields: Values["fields"] = {};
      for (const f of t.fields) {
        const v = d.fields[f.key];
        if (f.type === "date") fields[f.key] = v ? dayjs(v as string) : null;
        else if (f.type === "table") fields[f.key] = asRows(v);
        else fields[f.key] = Array.isArray(v) ? v.join("\n") : ((v as string | undefined) ?? "");
      }
      form.setFieldsValue({
        number: d.number,
        date: d.date ? dayjs(d.date) : null,
        notes: (d.fields.notes as string | undefined) ?? "",
        fields,
        body: Object.fromEntries(t.blocks.map((b) => [b.key, (d.body[b.key] ?? []).join("\n\n")])),
      });
      setDirty(false);
    },
    [form],
  );

  const load = useCallback(async (active: () => boolean = () => true) => {
    const [d, types] = await Promise.all([api<RckDocument>(`/rck/documents/${id}`), api<DocType[]>("/rck/doc-types")]);
    const t = types.find((x) => x.id === d.type);
    if (t && active()) fill(d, t);
  }, [id, fill]);
  useEffect(() => {
    load().catch(fail);
  }, [load, fail]);

  // Пока модель работает, форма заблокирована, поэтому обновление не затрёт правки.
  const pending = doc?.job?.status === "queued" || doc?.job?.status === "running";
  useEffect(() => {
    if (!pending) return;
    let checking = false;
    let stopped = false; // запоздалый ответ не должен затереть правки, начатые после разблокировки
    const t = setInterval(() => {
      if (checking) return;
      checking = true;
      load(() => !stopped).catch(fail).finally(() => {
        checking = false;
      });
    }, 3000);
    return () => {
      stopped = true;
      clearInterval(t);
    };
  }, [pending, load, fail]);

  useUnsavedWarning(dirty);

  if (!doc || !type) return <Skeleton active />;
  const hasText = doc.versions.length > 0;
  // Широкой таблице — вся страница, результаты проверки встают под форму.
  const wide = type.fields.some((f) => f.columns.length > 5);
  const writes = type.blocks.length > 0; // есть разделы, которые готовит модель
  const last = doc.versions[doc.versions.length - 1];

  // Поле, оставленное пустым, берётся из раннего документа или карточки проекта — в документ его не записываем.
  const save = async (): Promise<RckDocument> => {
    const v = form.getFieldsValue();
    const fields: Record<string, Value> = {};
    for (const f of type.fields) {
      const value = v.fields?.[f.key];
      if (f.type === "date") {
        if (value) fields[f.key] = (value as Dayjs).format("YYYY-MM-DD");
      } else if (f.type === "list") {
        const items = toLines(value as string);
        if (items.length) fields[f.key] = items;
      } else if (f.type === "table") {
        if ((value as Cells[])?.length) fields[f.key] = value as Cells[];
      } else if ((value as string)?.trim()) fields[f.key] = (value as string).trim();
    }
    if (v.notes?.trim()) fields.notes = v.notes.trim();
    const body = Object.fromEntries(type.blocks.map((b) => [b.key, paragraphs(v.body?.[b.key])]));
    // Нетронутая заготовка — не версия: первую подготовит модель.
    const untouched = !hasText && type.blocks.length > 0 && type.blocks.every((b) => body[b.key].join("\n\n") === (doc.body[b.key] ?? []).join("\n\n"));
    const saved = await api<RckDocument>(`/rck/documents/${doc.id}`, {
      method: "PUT",
      json: { number: v.number?.trim() ?? "", date: v.date ? v.date.format("YYYY-MM-DD") : null, fields, body: untouched ? null : body },
    });
    fill(saved, type);
    return saved;
  };

  // Все действия работают с сохранённым документом, поэтому правки сначала сохраняются.
  const run = async (action: (d: RckDocument) => Promise<void>) => {
    setBusy(true);
    try {
      await action(dirty ? await save() : doc);
    } catch (e) {
      fail(e as Error);
    } finally {
      setBusy(false);
    }
  };
  const start = (kind: "draft" | "check") =>
    run(async () => {
      await api(`/rck/documents/${doc.id}/${kind}`, { method: "POST" });
      await load();
    });
  const download = (kind: "file" | "conclusion") =>
    run(async () => {
      window.location.assign(`/api/rck/documents/${doc.id}/${kind}`);
    });
  const approve = () =>
    run(async (d) => {
      fill(await api<RckDocument>(`/rck/documents/${doc.id}/approve`, { method: "POST", json: { digest: d.digest } }), type);
      message.success("Документ утверждён");
    });

  const restore = (v: RckVersion) => {
    form.setFieldsValue({ body: Object.fromEntries(type.blocks.map((b) => [b.key, (v.body[b.key] ?? []).join("\n\n")])) });
    setDirty(true);
    message.info(`В форму подставлен текст версии ${v.version} — сохраните, чтобы вернуть его`);
  };

  const takenFrom = (key: string) => (doc.inherited[key] ? `Взято из документа «${doc.inherited[key]}»` : "Взято из карточки проекта");
  const fromProject = (key: string) => {
    const v = doc.values[key];
    if (Array.isArray(v)) return v.filter((x) => typeof x === "string").join("\n");
    return v && /^\d{4}-\d{2}-\d{2}$/.test(v) ? dayjs(v).format("DD.MM.YYYY") : v;
  };

  const locked = !doc.can_edit || pending || busy;
  const control = (f: Field) => {
    if (f.type === "table") {
      const rows = asRows(doc.values[f.key]);
      const own = asRows(doc.fields[f.key]).length > 0;
      return <TableField columns={f.columns} disabled={locked} computed={dirty ? undefined : rows} inherited={own ? undefined : rows} />;
    }
    if (f.type === "date") return <DatePicker format="DD.MM.YYYY" placeholder={fromProject(f.key) || "Выберите дату"} />;
    if (f.type === "list") return <Input.TextArea autoSize={{ minRows: 2, maxRows: 12 }} placeholder={fromProject(f.key)} />;
    if (f.type === "choice") return <Select style={{ width: 160 }} options={f.options.map((value) => ({ value, label: value }))} placeholder="Выберите" />;
    return <Input placeholder={fromProject(f.key)} inputMode={f.type === "number" ? "decimal" : undefined} style={f.type === "number" ? { width: 200 } : undefined} />;
  };

  return (
    <Flex vertical gap={16}>
      <Link to={`/rck/${doc.project_id}`}>
        <ArrowLeftOutlined /> {doc.project_name}
      </Link>
      <Flex justify="space-between" align="center" gap={16} wrap style={{ position: "sticky", top: 0, zIndex: 10, background: token.colorBgLayout, padding: "8px 0" }}>
        <Space wrap>
          <Typography.Title level={4} style={{ margin: 0 }}>
            {doc.name}
          </Typography.Title>
          {doc.status === "approved" ? <Tag color="green">утверждён</Tag> : <Tag color="orange">черновик</Tag>}
          {dirty && <Tag color="blue">есть несохранённые правки</Tag>}
        </Space>
        <Space wrap>
          {doc.can_edit && (
            <>
              <Button type={hasText || !writes ? "primary" : "default"} disabled={(!dirty && (writes || hasText)) || pending} loading={busy} onClick={() => run(async () => {
                if (!dirty) await save(); // первая версия формы без текста
                message.success("Сохранено");
              })}>
                Сохранить
              </Button>
              {writes && <Button type={hasText ? "default" : "primary"} icon={<RobotOutlined />} disabled={busy} loading={pending && doc.job?.kind === "rck_draft"} onClick={() => start("draft")}>
                {hasText ? "Подготовить заново" : "Подготовить текст"}
              </Button>}
              {type.checklist.length > 0 && <Button disabled={!hasText || busy || pending} loading={pending && doc.job?.kind === "rck_check"} onClick={() => start("check")}>
                Проверить по чек-листу
              </Button>}
            </>
          )}
          <Button icon={<DownloadOutlined />} disabled={!hasText || busy} onClick={() => download("file")}>
            {type.output === "map" ? "PPTX" : type.output.toUpperCase()}
          </Button>
          <Button icon={<DownloadOutlined />} disabled={!hasText || busy} onClick={() => download("conclusion")}>
            Заключение
          </Button>
          {doc.can_approve && (
            <Button type="primary" disabled={!hasText || busy || pending} onClick={approve}>
              Утвердить
            </Button>
          )}
        </Space>
      </Flex>

      {!doc.verified && (
        <Alert type="warning" showIcon title="Форма не сверена с методическими рекомендациями ФЦК: сверьте состав документа с действующей методикой." />
      )}
      {doc.job?.status === "failed" && <Alert type="error" showIcon title={doc.job.error ?? "Сбой задачи"} />}
      {pending && <Alert type="info" showIcon title={doc.job?.kind === "rck_check" ? "Модель проверяет документ по чек-листу…" : "Модель готовит текст документа…"} />}
      {!!last?.meta.fallback?.length && (
        <Alert type="warning" showIcon title="Модель подготовила не все разделы: в них оставлена заготовка с пометками «уточнить»." />
      )}
      {!!last?.meta.kept?.length && (
        <Alert type="warning" showIcon title="Модель подготовила не все разделы: в остальных оставлен прежний текст." />
      )}
      {doc.review.facts.length > 0 && (
        <Alert
          type="warning"
          showIcon
          title="В тексте есть сведения, которых нет в карточке проекта и полях документа"
          description={doc.review.facts.map((f) => `${f.kind} «${f.fragment}»`).join("; ")}
        />
      )}

      <Row gutter={[24, 16]}>
        <Col xs={24} lg={wide ? 24 : 15}>
          <Form form={form} layout="vertical" disabled={locked} onValuesChange={() => setDirty(true)}>
            <Card title="Сведения" size="small">
              <Space wrap align="start">
                {type.numbered && (
                  <Form.Item name="number" label="Номер">
                    <Input style={{ width: 160 }} maxLength={100} />
                  </Form.Item>
                )}
                <Form.Item name="date" label="Дата">
                  <DatePicker format="DD.MM.YYYY" />
                </Form.Item>
              </Space>
              {type.fields.map((f) => (
                <Form.Item
                  key={f.key}
                  name={["fields", f.key]}
                  // required у Form.Item только рисует звёздочку: черновик можно сохранить и неполным.
                  required={f.required}
                  label={f.type === "list" ? `${f.label} — по одному в строке` : f.label}
                  extra={doc.status === "draft" && f.source_key && !doc.fields[f.key] && doc.values[f.key] ? takenFrom(f.source_key) : undefined}
                >
                  {control(f)}
                </Form.Item>
              ))}
              {type.results.length > 0 && (
                <Descriptions
                  title="Расчётные показатели"
                  size="small"
                  bordered
                  column={1}
                  style={{ marginBottom: 24 }}
                  items={type.results.map((r) => ({ key: r.key, label: r.label, children: dirty ? "после сохранения" : ((doc.values[r.key] as string | undefined) ?? "не хватает данных") }))}
                />
              )}
              {writes && <Form.Item name="notes" label="Исходные сведения для модели" extra="В документ не попадают. Укажите факты, сроки и решения, которые нужно отразить в тексте">
                <Input.TextArea autoSize={{ minRows: 3, maxRows: 12 }} />
              </Form.Item>}
            </Card>
            {writes && <Card title="Текст (абзацы разделяются пустой строкой)" size="small" style={{ marginTop: 16 }}>
              {type.blocks.map((b) => (
                <Form.Item key={b.key} name={["body", b.key]} label={b.label || "Вводная часть"} extra={last?.meta.manual?.includes(b.key) ? "Написано вручную: модель этот раздел не изменит. Чтобы она написала его сама, очистите поле" : undefined}>
                  <Input.TextArea autoSize={{ minRows: 3, maxRows: 24 }} />
                </Form.Item>
              ))}
            </Card>}
          </Form>
        </Col>
        <Col xs={24} lg={wide ? 24 : 9}>
          <ReviewPanel doc={doc} type={type} onRestore={doc.can_edit && !pending ? restore : undefined} />
        </Col>
      </Row>
    </Flex>
  );
}
