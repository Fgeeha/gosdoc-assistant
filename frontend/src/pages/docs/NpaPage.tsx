import { App, Button, Card, Checkbox, DatePicker, Input, List, Modal, Select, Space, Table, Tag, Timeline, Typography, Upload } from "antd";
import type { UploadFile } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Me } from "../../api";

interface Edition {
  id: number;
  effective_from: string;
  effective_to: string | null;
  status: "queued" | "indexed" | "failed";
  error: string | null;
}

export interface Act {
  id: number;
  organization_id: number | null;
  label: string;
  repealed_at: string | null;
  repealed_note: string;
  editions: Edition[];
}

interface Change {
  at: string;
  act: string;
  change: string;
}

const CHANGE = { added: "добавлен", new_edition: "новая редакция", repealed: "утратил силу", restored: "восстановлен", reindexed: "переиндексация" };
// Материалы РЦК по заголовку не распознаются: вид и номер указывает сотрудник.
const MATERIALS = [
  { value: "", label: "Нормативный акт" },
  { value: "methodical", label: "Методические рекомендации ФЦК" },
  { value: "commission_report", label: "Заключение сертификационной комиссии" },
];
const fmt = (d: string | null) => (d ? dayjs(d).format("DD.MM.YYYY") : "");

function EditionLine({ e }: { e: Edition }) {
  return (
    <span>
      с {fmt(e.effective_from)}
      {e.effective_to ? ` по ${fmt(e.effective_to)}` : " (действующая)"}{" "}
      {e.status === "queued" && <Tag color="processing">индексируется</Tag>}
      {e.status === "failed" && <Tag color="error" title={e.error ?? ""}>ошибка</Tag>}
    </span>
  );
}

export default function NpaPage({ me }: { me: Me }) {
  const { message } = App.useApp();
  const [acts, setActs] = useState<Act[]>([]);
  const [changes, setChanges] = useState<Change[]>([]);
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [shared, setShared] = useState(false);
  const [from, setFrom] = useState<Dayjs | null>(null);
  const [material, setMaterial] = useState({ kind: "", number: "", title: "" });
  const [repeal, setRepeal] = useState<{ act: Act; date: Dayjs | null; note: string } | null>(null);
  const [query, setQuery] = useState("");
  const canEdit = me.roles.includes("npa_admin") || me.roles.includes("sys_admin");
  const isSys = me.roles.includes("sys_admin");
  const fail = useCallback((e: Error) => message.error(e.message), [message]);

  const load = useCallback(() => {
    api<Act[]>("/npa/acts").then(setActs).catch(fail);
    api<Change[]>("/npa/changes").then(setChanges).catch(fail);
  }, [fail]);
  useEffect(load, [load]);

  const indexing = acts.some((a) => a.editions.some((e) => e.status === "queued"));
  useEffect(() => {
    if (!indexing) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [indexing, load]);

  const needle = query.trim().toLowerCase();
  const shown = needle ? acts.filter((a) => a.label.toLowerCase().includes(needle)) : acts;

  const upload = async () => {
    const body = new FormData();
    files.forEach((f) => body.append("files", f.originFileObj as File));
    body.append("shared", String(shared));
    if (from) body.append("effective_from", from.format("YYYY-MM-DD"));
    if (material.kind) Object.entries(material).forEach(([k, v]) => body.append(k, v));
    try {
      const res = await api<{ name: string; ok: boolean; message: string }[]>("/npa/upload", { method: "POST", body });
      res.forEach((r) => (r.ok ? message.success(`${r.name}: ${r.message}`) : message.error(`${r.name}: ${r.message}`)));
      setFiles([]);
      setMaterial({ kind: "", number: "", title: "" });
      load();
    } catch (e) {
      fail(e as Error);
    }
  };

  const saveRepeal = async () => {
    if (!repeal) return;
    await api(`/npa/acts/${repeal.act.id}`, {
      method: "PATCH",
      json: { repealed_at: repeal.date ? repeal.date.format("YYYY-MM-DD") : null, repealed_note: repeal.note },
    }).catch(fail);
    setRepeal(null);
    load();
  };

  return (
    <Space direction="vertical" size="large" style={{ width: "100%" }}>
      {canEdit && (
        <Card title="Загрузка актов и редакций">
          <Typography.Paragraph type="secondary">
            DOCX, HTML, PDF по одному, пакетом или zip-архивом. Вид, номер и дата акта определяются по заголовку; повторная
            загрузка акта — новая редакция (дата начала — «в ред. от …» в заголовке или указанная ниже).
            Методические рекомендации и заключения комиссий загружаются по одному файлу с указанием обозначения: они
            используются только в проектах РЦК.
          </Typography.Paragraph>
          <Space wrap align="start">
            <Select style={{ width: 320 }} options={MATERIALS} value={material.kind} onChange={(kind) => setMaterial({ ...material, kind })} />
            {material.kind && (
              <>
                <Input placeholder={material.kind === "methodical" ? "обозначение, например МР-43-2026" : "обозначение: регион и год"} style={{ width: 280 }} maxLength={100} value={material.number} onChange={(e) => setMaterial({ ...material, number: e.target.value })} />
                <Input placeholder="название" style={{ width: 320 }} maxLength={1000} value={material.title} onChange={(e) => setMaterial({ ...material, title: e.target.value })} />
              </>
            )}
            <Upload multiple accept=".docx,.html,.htm,.pdf,.zip" fileList={files} beforeUpload={() => false} onChange={({ fileList }) => setFiles(fileList)}>
              <Button>Выбрать файлы</Button>
            </Upload>
            <DatePicker placeholder="редакция действует с" format="DD.MM.YYYY" value={from} onChange={setFrom} />
            {isSys && <Checkbox checked={shared} onChange={(e) => setShared(e.target.checked)}>общий акт для всех организаций</Checkbox>}
            <Button type="primary" disabled={!files.length || (!!material.kind && !material.number.trim())} onClick={upload}>
              Загрузить
            </Button>
          </Space>
        </Card>
      )}

      <Card
        title={`Нормативная база · ${shown.length === acts.length ? acts.length : `${shown.length} из ${acts.length}`}`}
        extra={<Input.Search allowClear placeholder="Поиск по названию или номеру" style={{ width: 320 }} onChange={(e) => setQuery(e.target.value)} />}
      >
        <Table
          rowKey="id"
          size="small"
          dataSource={shown}
          scroll={{ x: "max-content" }}
          expandable={{
            rowExpandable: (a) => a.editions.length > 1,
            expandedRowRender: (a) => (
              <Timeline
                style={{ margin: "8px 0 -16px" }}
                items={[...a.editions].reverse().map((e) => ({
                  key: e.id,
                  color: e.effective_to ? "gray" : "green",
                  content: <EditionLine e={e} />,
                }))}
              />
            ),
          }}
          columns={[
            { title: "Акт", dataIndex: "label", render: (label: string, a) => <Link to={`/npa/${a.id}`}>{label}</Link> },
            { title: "", width: 120, render: (_, a) => (a.organization_id === null ? <Tag>общий</Tag> : <Tag color="blue">ведомственный</Tag>) },
            {
              title: "Редакции",
              width: 300,
              // В строке — только последняя редакция; вся история раскрывается под строкой.
              render: (_, a) => {
                const last = a.editions[a.editions.length - 1];
                if (!last) return null;
                const rest = a.editions.length - 1;
                return (
                  <Space size={4} wrap>
                    <EditionLine e={last} />
                    {rest > 0 && <Typography.Text type="secondary">· ещё {rest}</Typography.Text>}
                    {a.editions.slice(0, -1).some((e) => e.status === "queued") && <Tag color="processing">индексируется</Tag>}
                    {a.editions.slice(0, -1).some((e) => e.status === "failed") && <Tag color="error">ошибка в истории</Tag>}
                  </Space>
                );
              },
            },
            { title: "Утратил силу", render: (_, a) => (a.repealed_at ? <Tag color="red">с {fmt(a.repealed_at)}</Tag> : null) },
            ...(canEdit
              ? [
                  {
                    title: "",
                    render: (_: unknown, a: Act) => (
                      <Space>
                        <a onClick={() => setRepeal({ act: a, date: a.repealed_at ? dayjs(a.repealed_at) : null, note: a.repealed_note })}>сменить статус</a>
                        <a onClick={() => api(`/npa/acts/${a.id}/reindex`, { method: "POST" }).then(load).catch(fail)}>переиндексировать</a>
                      </Space>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Card>

      <Card title="Журнал изменений">
        <List
          size="small"
          dataSource={changes.slice(0, 50)}
          renderItem={(c) => (
            <List.Item>
              {dayjs(c.at).format("DD.MM.YYYY HH:mm")} — {CHANGE[c.change as keyof typeof CHANGE] ?? c.change}: {c.act}
            </List.Item>
          )}
        />
      </Card>

      <Modal open={!!repeal} title="Сменить статус акта" okText="Сохранить" onOk={saveRepeal} onCancel={() => setRepeal(null)}>
        <Space direction="vertical" style={{ width: "100%" }}>
          <DatePicker placeholder="утратил силу с (пусто — действует)" format="DD.MM.YYYY" value={repeal?.date} onChange={(d) => repeal && setRepeal({ ...repeal, date: d })} />
          <Input.TextArea rows={3} placeholder="Каким актом отменён" value={repeal?.note} onChange={(e) => repeal && setRepeal({ ...repeal, note: e.target.value })} />
        </Space>
      </Modal>
    </Space>
  );
}
