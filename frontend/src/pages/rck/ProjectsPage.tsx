import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Flex, Input, Modal, Table } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type Me } from "../../api";
import ProjectForm from "./ProjectForm";
import type { Project } from "./types";

export default function ProjectsPage({ me }: { me: Me }) {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const canCreate = me.roles.includes("rck_pm");

  useEffect(() => {
    api<Project[]>("/rck/projects").then(setProjects).catch((e: Error) => message.error(e.message));
  }, [message]);

  const needle = query.trim().toLowerCase();
  const shown = (projects ?? []).filter((p) => `${p.name} ${p.enterprise} ${p.flow}`.toLowerCase().includes(needle));

  return (
    <Card>
      <Flex justify="space-between" align="center" gap={16} wrap style={{ marginBottom: 16 }}>
        <Input.Search allowClear placeholder="Проект, предприятие или поток" style={{ width: 320 }} onChange={(e) => setQuery(e.target.value)} />
        {canCreate && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            Новый проект
          </Button>
        )}
      </Flex>
      <Table
        rowKey="id"
        size="small"
        scroll={{ x: 800 }}
        loading={projects === null}
        dataSource={shown}
        locale={{ emptyText: needle ? "Ничего не найдено" : canCreate ? "Проектов пока нет — нажмите «Новый проект»" : "В вашем подразделении проектов пока нет" }}
        onRow={(p) => ({ onClick: () => navigate(`/rck/${p.id}`), style: { cursor: "pointer" } })}
        columns={[
          { title: "Проект", dataIndex: "name", render: (name: string, p) => <Link to={`/rck/${p.id}`}>{name}</Link> },
          { title: "Предприятие", dataIndex: "enterprise" },
          { title: "Пилотный поток", dataIndex: "flow", render: (f: string) => f || "не выбран" },
          { title: "Руководитель проекта", dataIndex: "owner_name" },
          { title: "Создан", dataIndex: "created_at", width: 120, render: (d: string) => dayjs(d).format("DD.MM.YYYY") },
        ]}
      />
      <Modal open={creating} title="Новый проект" footer={null} width={720} destroyOnHidden keyboard={false} mask={{ closable: false }} onCancel={() => setCreating(false)}>
        <ProjectForm onSaved={(p) => navigate(`/rck/${p.id}`)} />
      </Modal>
    </Card>
  );
}
