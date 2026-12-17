// Карточка проекта: из неё заполняются одинаковые поля всех документов.
import { App, Button, DatePicker, Form, Input, Space } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { api } from "../../api";
import { toLines, type ProjectDetail } from "./types";
import { useUnsavedWarning } from "./useUnsavedWarning";

interface Props {
  project?: ProjectDetail;
  onSaved: (p: ProjectDetail) => void;
}

const toValues = (p: ProjectDetail) => ({
  ...p.data,
  name: p.name,
  enterprise: p.enterprise,
  flow: p.flow,
  started_on: p.data.started_on ? dayjs(p.data.started_on) : null,
  team: (p.data.team ?? []).join("\n"),
});

export default function ProjectForm({ project, onSaved }: Props) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  useUnsavedWarning(dirty && !!project); // окно нового проекта закрывается только явно
  const locked = !!project && !project.can_edit;

  const save = async (v: Record<string, never>) => {
    const { name, enterprise, flow, started_on, team, ...rest } = v as Record<string, string> & { started_on?: dayjs.Dayjs };
    const data = Object.fromEntries(Object.entries(rest).map(([k, x]) => [k, x ?? ""]));
    setBusy(true);
    try {
      const saved = await api<ProjectDetail>(project ? `/rck/projects/${project.id}` : "/rck/projects", {
        method: project ? "PUT" : "POST",
        json: {
          name,
          enterprise,
          flow: flow ?? "",
          data: { ...data, started_on: started_on ? started_on.format("YYYY-MM-DD") : null, team: toLines(team) },
        },
      });
      message.success("Карточка проекта сохранена");
      form.setFieldsValue(toValues(saved)); // сервер поправил заглавные буквы
      setDirty(false);
      onSaved(saved);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Form form={form} layout="vertical" disabled={locked} initialValues={project && toValues(project)} onValuesChange={() => setDirty(true)} onFinish={save}>
      <Form.Item name="name" label="Наименование проекта" rules={[{ required: true, whitespace: true, message: "Укажите наименование" }]}>
        <Input placeholder="Оптимизация процесса сборки" />
      </Form.Item>
      <Form.Item name="enterprise" label="Предприятие-участник" rules={[{ required: true, whitespace: true, message: "Укажите предприятие" }]}>
        <Input />
      </Form.Item>
      <Form.Item name="flow" label="Пилотный поток" extra="Можно заполнить после выбора потока">
        <Input />
      </Form.Item>
      <Space wrap align="start">
        <Form.Item name="inn" label="ИНН предприятия">
          <Input style={{ width: 180 }} />
        </Form.Item>
        <Form.Item name="started_on" label="Дата начала мероприятий">
          <DatePicker format="DD.MM.YYYY" />
        </Form.Item>
      </Space>
      <Space wrap align="start">
        <Form.Item name="head_position" label="Должность руководителя предприятия">
          <Input style={{ width: 300 }} />
        </Form.Item>
        <Form.Item name="head_name" label="Руководитель («И.О. Фамилия»)">
          <Input style={{ width: 240 }} />
        </Form.Item>
      </Space>
      <Space wrap align="start">
        <Form.Item name="pm_position" label="Должность руководителя проекта РЦК">
          <Input style={{ width: 300 }} />
        </Form.Item>
        <Form.Item name="pm_name" label="Руководитель проекта («И.О. Фамилия»)">
          <Input style={{ width: 240 }} />
        </Form.Item>
      </Space>
      <Form.Item name="team" label="Рабочая группа (ФИО, должность — по одному в строке)">
        <Input.TextArea autoSize={{ minRows: 3, maxRows: 12 }} />
      </Form.Item>
      <Form.Item name="goals" label="Цели проекта">
        <Input.TextArea autoSize={{ minRows: 2, maxRows: 10 }} />
      </Form.Item>
      <Form.Item name="baseline" label="Исходные показатели" extra="Цифры, которых нет в карточке или документе, система пометит как неподтверждённые">
        <Input.TextArea autoSize={{ minRows: 2, maxRows: 10 }} />
      </Form.Item>
      {!locked && (
        <Button type="primary" htmlType="submit" loading={busy}>
          Сохранить карточку
        </Button>
      )}
    </Form>
  );
}
