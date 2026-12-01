import { FileSearchOutlined, MailOutlined, TableOutlined } from "@ant-design/icons";
import { Button, Card, Col, Empty, Flex, Row, Skeleton, Tag, theme, Typography } from "antd";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { CHECK_STATUS, type CheckJob } from "./docs/ChecksPage";
import { DeadlineTag } from "./letters/deadline";
import type { Letter } from "./letters/types";

const MODULES = [
  { title: "Проверить документ", text: "Ссылки на НПА и соответствие содержания нормам.", to: "/check", icon: <FileSearchOutlined /> },
  { title: "Подготовить письмо", text: "Служебное письмо по ГОСТ Р 7.0.97-2016 на бланке организации.", to: "/letters/new", icon: <MailOutlined /> },
  { title: "Перенести таблицу", text: "Данные из одной таблицы в шаблон другой с проверкой.", to: "/tables", icon: <TableOutlined /> },
];
const TOP = 5;

function Rows<T>({ items, empty, render }: { items: T[] | null; empty: ReactNode; render: (item: T) => ReactNode }) {
  if (items === null) return <Skeleton active paragraph={{ rows: 3 }} title={false} />;
  if (!items.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={empty} />;
  return <Flex vertical gap={12}>{items.map(render)}</Flex>;
}

export default function HomePage() {
  const { token } = theme.useToken();
  const navigate = useNavigate();
  const [letters, setLetters] = useState<Letter[] | null>(null);
  const [checks, setChecks] = useState<CheckJob[] | null>(null);

  useEffect(() => {
    // Сводка не должна ломать главную: при ошибке блок просто пустой.
    api<Letter[]>("/letters").then(setLetters).catch(() => setLetters([]));
    api<CheckJob[]>("/docs-check/jobs").then(setChecks).catch(() => setChecks([]));
  }, []);

  // Черновики, ближайший срок — первым; письма без срока — в конце.
  const drafts = letters
    ?.filter((l) => l.is_draft)
    .sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999"));

  return (
    <Flex vertical gap={24}>
      <Row gutter={[16, 16]}>
        {MODULES.map((m) => (
          <Col xs={24} md={8} key={m.to}>
            {/* Ссылка, а не onClick: до карточки можно дойти с клавиатуры и открыть её в новой вкладке. */}
            <Link to={m.to} style={{ display: "block", height: "100%" }}>
            <Card hoverable style={{ height: "100%" }}>
              <Flex gap={16} align="start">
                <span style={{ fontSize: 28, color: token.colorPrimary }}>{m.icon}</span>
                <div>
                  <Typography.Title level={5} style={{ margin: 0 }}>
                    {m.title}
                  </Typography.Title>
                  <Typography.Text type="secondary">{m.text}</Typography.Text>
                </div>
              </Flex>
            </Card>
            </Link>
          </Col>
        ))}
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card title="Письма в работе" extra={<Link to="/letters">Все письма</Link>} style={{ height: "100%" }}>
            <Rows
              items={drafts ? drafts.slice(0, TOP) : null}
              empty={
                <>
                  Черновиков нет. <Link to="/letters/new">Подготовить письмо</Link>
                </>
              }
              render={(l) => (
                <Flex key={l.id} justify="space-between" gap={12}>
                  <Link to={`/letters/${l.id}`} style={{ minWidth: 0 }}>
                    <Typography.Text ellipsis style={{ color: "inherit" }}>
                      № {l.id} · {l.addressee.split("\n")[0] || "без адресата"}
                    </Typography.Text>
                  </Link>
                  <DeadlineTag deadline={l.deadline} />
                </Flex>
              )}
            />
            {!!drafts && drafts.length > TOP && (
              <Typography.Paragraph type="secondary" style={{ margin: "12px 0 0" }}>
                Показаны {TOP} из {drafts.length} с ближайшим сроком.
              </Typography.Paragraph>
            )}
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card title="Последние проверки" extra={<Link to="/check">Все проверки</Link>} style={{ height: "100%" }}>
            <Rows
              items={checks ? checks.slice(0, TOP) : null}
              empty={
                <>
                  Проверок пока нет. <Link to="/check">Проверить документ</Link>
                </>
              }
              render={(j) => (
                <Flex key={j.id} justify="space-between" gap={12}>
                  <Typography.Text ellipsis style={{ minWidth: 0 }}>
                    {j.input_name ?? "файл удалён"}
                  </Typography.Text>
                  {j.status === "done" ? (
                    <Button type="link" size="small" style={{ padding: 0 }} onClick={() => navigate(`/check/${j.id}`)}>
                      замечаний: {j.result.findings ?? 0}
                      {j.result.critical ? `, критичных ${j.result.critical}` : ""}
                    </Button>
                  ) : (
                    <Tag color={CHECK_STATUS[j.status].color}>{CHECK_STATUS[j.status].text}</Tag>
                  )}
                </Flex>
              )}
            />
          </Card>
        </Col>
      </Row>

      <Typography.Text type="secondary">
        Все результаты, подготовленные автоматически, являются черновиками и требуют проверки сотрудником.
      </Typography.Text>
    </Flex>
  );
}
