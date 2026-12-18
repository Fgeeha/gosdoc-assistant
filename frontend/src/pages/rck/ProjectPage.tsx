import { ArrowLeftOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Flex, Skeleton, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../../api";
import ProjectForm from "./ProjectForm";
import type { DocType, DocumentRow, ProjectDetail, RckDocument } from "./types";

// Порядок этапов; незнакомый этап встаёт в конец.
const STAGES = ["Старт", "Диагностика", "Внедрение", "Завершение"];
const FORMAT: Record<DocType["output"], string> = { docx: "Word", xlsx: "Excel", pptx: "PowerPoint", map: "PowerPoint" };
const order = (stage: string) => (STAGES.includes(stage) ? STAGES.indexOf(stage) : STAGES.length);

export default function ProjectPage() {
  const { id } = useParams();
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [types, setTypes] = useState<DocType[]>([]);
  const [creating, setCreating] = useState<string | null>(null);
  const fail = useCallback((e: Error) => message.error(e.message), [message]);

  useEffect(() => {
    api<ProjectDetail>(`/rck/projects/${id}`).then(setProject).catch(fail);
    api<DocType[]>("/rck/doc-types").then(setTypes).catch(fail);
  }, [id, fail]);

  if (!project) return <Skeleton active />;

  const create = (type: string) => {
    setCreating(type);
    api<RckDocument>(`/rck/projects/${project.id}/documents`, { method: "POST", json: { type } })
      .then((d) => navigate(`/rck/documents/${d.id}`))
      .catch(fail)
      .finally(() => setCreating(null));
  };

  const stages = [...new Set(types.map((t) => t.stage))].sort((a, b) => order(a) - order(b));
  const documents = (type: DocType) => {
    const rows = project.documents.filter((d) => d.type === type.id);
    return (
      <div key={type.id}>
        <Flex justify="space-between" align="center" gap={12} wrap>
          <Typography.Text strong>
            {type.order}. {type.name} <Tag>{FORMAT[type.output]}</Tag>
          </Typography.Text>
          {project.can_edit && (
            <Button size="small" icon={<PlusOutlined />} loading={creating === type.id} onClick={() => create(type.id)}>
              {rows.length ? "Ещё один" : "Создать"}
            </Button>
          )}
        </Flex>
        {rows.length > 0 && (
          <Table<DocumentRow>
            rowKey="id"
            size="small"
            showHeader={false}
            pagination={false}
            scroll={{ x: 560 }}
            style={{ marginTop: 8 }}
            dataSource={rows}
            columns={[
              {
                title: "Документ",
                render: (_, d) => (
                  <Link to={`/rck/documents/${d.id}`}>
                    {d.cycle ? `Цикл № ${d.cycle}` : type.numbered ? `№ ${d.number || "без номера"}` : "Документ"}
                    {d.date ? ` от ${dayjs(d.date).format("DD.MM.YYYY")}` : ""}
                  </Link>
                ),
              },
              { title: "Версия", width: 120, render: (_, d) => (d.version ? `версия ${d.version}` : "без текста") },
              { title: "Пробелы", width: 130, render: (_, d) => (d.gaps ? <Tag color="orange">замечаний: {d.gaps}</Tag> : null) },
              {
                title: "Статус",
                width: 130,
                render: (_, d) => (d.status === "approved" ? <Tag color="green">утверждён</Tag> : <Tag>черновик</Tag>),
              },
            ]}
          />
        )}
      </div>
    );
  };

  return (
    <Flex vertical gap={16}>
      <Link to="/rck">
        <ArrowLeftOutlined /> К списку проектов
      </Link>
      <div>
        <Typography.Title level={4} style={{ margin: 0 }}>
          {project.name}
        </Typography.Title>
        <Typography.Text type="secondary">
          {project.enterprise} · {project.flow ? `поток «${project.flow}»` : "пилотный поток не выбран"}
          {project.owner_name && ` · ${project.owner_name}`}
        </Typography.Text>
      </div>
      <Tabs
        items={[
          {
            key: "documents",
            label: "Документы",
            children: (
              <Flex vertical gap={16}>
                {stages.map((stage) => (
                  <Card key={stage} title={stage} size="small">
                    <Flex vertical gap={20}>{types.filter((t) => t.stage === stage).map(documents)}</Flex>
                  </Card>
                ))}
              </Flex>
            ),
          },
          {
            key: "card",
            label: "Карточка проекта",
            children: (
              <Card>
                <ProjectForm project={project} onSaved={setProject} />
              </Card>
            ),
          },
        ]}
      />
    </Flex>
  );
}
