import { ArrowLeftOutlined } from "@ant-design/icons";
import { Alert, Card, Empty, Flex, Result, Select, Skeleton, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api";
import type { Act } from "./NpaPage";

interface Chunk {
  path: string;
  heading: string;
  text: string;
}

const fmt = (d: string) => dayjs(d).format("DD.MM.YYYY");

export default function ActPage() {
  const { id } = useParams();
  const [act, setAct] = useState<Act | null>(null);
  const [missing, setMissing] = useState(false);
  const [editionId, setEditionId] = useState<number | null>(null);
  const [chunks, setChunks] = useState<Chunk[] | null>(null);

  // В обоих эффектах ответ на устаревший запрос отбрасывается: иначе при быстрой смене
  // акта или редакции под выбранной редакцией мог бы оказаться текст предыдущей.
  useEffect(() => {
    let stale = false;
    setAct(null);
    setMissing(false);
    setEditionId(null);
    setChunks(null);
    api<Act>(`/npa/acts/${id}`)
      .then((a) => {
        if (stale) return;
        setAct(a);
        // По умолчанию — последняя редакция; у акта без редакций текста нет.
        const last = a.editions[a.editions.length - 1];
        setEditionId(last?.id ?? null);
        if (!last) setChunks([]);
      })
      .catch(() => !stale && setMissing(true));
    return () => {
      stale = true;
    };
  }, [id]);

  useEffect(() => {
    if (editionId === null) return;
    let stale = false;
    setChunks(null);
    api<Chunk[]>(`/npa/acts/${id}/editions/${editionId}/text`)
      .then((c) => !stale && setChunks(c))
      .catch(() => !stale && setChunks([]));
    return () => {
      stale = true;
    };
  }, [id, editionId]);

  const back = (
    <Link to="/npa">
      <ArrowLeftOutlined /> К нормативной базе
    </Link>
  );
  if (missing) return <Result status="404" title="Акт не найден" extra={back} />;
  if (!act) return <Skeleton active />;

  const edition = act.editions.find((e) => e.id === editionId);
  return (
    <Flex vertical gap={16}>
      {back}
      <Typography.Title level={4} style={{ margin: 0 }}>
        {act.label}
      </Typography.Title>
      <Space wrap>
        {act.organization_id === null ? <Tag>общий</Tag> : <Tag color="blue">ведомственный</Tag>}
        {act.repealed_at ? <Tag color="red">утратил силу с {fmt(act.repealed_at)}</Tag> : <Tag color="green">действует</Tag>}
        <Select
          style={{ minWidth: 300 }}
          value={editionId}
          onChange={setEditionId}
          options={[...act.editions].reverse().map((e) => ({
            value: e.id,
            label: `Редакция с ${fmt(e.effective_from)}${e.effective_to ? ` по ${fmt(e.effective_to)}` : " (действующая)"}`,
          }))}
        />
      </Space>
      {act.repealed_note && <Alert type="error" title={act.repealed_note} />}
      {edition?.effective_to && <Alert type="warning" showIcon title="Вы смотрите недействующую редакцию." />}
      {edition?.status === "queued" && <Alert type="info" showIcon title="Редакция ещё индексируется — текст появится после обработки." />}
      {edition?.status === "failed" && <Alert type="error" showIcon title={`Редакция не обработана: ${edition.error ?? "ошибка"}`} />}
      <Card>
        {chunks === null ? (
          <Skeleton active />
        ) : !chunks.length ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Текста редакции нет" />
        ) : (
          chunks.map((c, i) => (
            <div key={i}>
              {c.heading && c.heading !== chunks[i - 1]?.heading && (
                <Typography.Title level={5} style={{ margin: "20px 0 8px" }}>
                  {c.heading}
                </Typography.Title>
              )}
              <Flex gap={16} style={{ marginBottom: 8 }}>
                <Typography.Text type="secondary" style={{ flex: "0 0 150px", fontSize: 13 }}>
                  {c.path}
                </Typography.Text>
                <Typography.Text style={{ whiteSpace: "pre-wrap" }}>{c.text}</Typography.Text>
              </Flex>
            </div>
          ))
        )}
      </Card>
    </Flex>
  );
}
