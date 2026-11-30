import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Flex, Input, Segmented, Table, Tag } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../../api";
import { DeadlineTag } from "./deadline";
import type { Letter, LetterType } from "./types";

type Filter = "all" | "draft" | "approved";

export default function LettersPage() {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [letters, setLetters] = useState<Letter[] | null>(null);
  const [types, setTypes] = useState<LetterType[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");

  useEffect(() => {
    const fail = (e: Error) => message.error(e.message);
    api<Letter[]>("/letters").then(setLetters).catch(fail);
    api<LetterType[]>("/letters/types").then(setTypes).catch(fail);
  }, [message]);

  const typeName = Object.fromEntries(types.map((t) => [t.id, t.name]));
  const needle = query.trim().toLowerCase();
  const all = letters ?? [];
  const drafts = all.filter((l) => l.is_draft).length;
  const shown = all.filter(
    (l) =>
      (filter === "all" || (filter === "draft") === l.is_draft) &&
      (!needle || `${l.addressee} ${l.outgoing_number ?? ""}`.toLowerCase().includes(needle)),
  );

  return (
    <Card>
      <Flex justify="space-between" align="center" gap={16} wrap style={{ marginBottom: 16 }}>
        <Flex gap={16} wrap>
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: `Все · ${all.length}` },
              { value: "draft", label: `Черновики · ${drafts}` },
              { value: "approved", label: `Утверждённые · ${all.length - drafts}` },
            ]}
          />
          <Input.Search allowClear placeholder="Адресат или исх. номер" style={{ width: 280 }} onChange={(e) => setQuery(e.target.value)} />
        </Flex>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate("/letters/new")}>
          Новое письмо
        </Button>
      </Flex>
      <Table
        rowKey="id"
        size="small"
        scroll={{ x: 900 }}
        loading={letters === null}
        dataSource={shown}
        locale={{ emptyText: all.length ? "По выбранному фильтру писем нет" : "Писем пока нет — нажмите «Новое письмо»" }}
        onRow={(l) => ({ onClick: () => navigate(`/letters/${l.id}`), style: { cursor: "pointer" } })}
        columns={[
          { title: "№", dataIndex: "id", width: 70, render: (id: number) => <Link to={`/letters/${id}`}>{id}</Link> },
          { title: "Адресат", dataIndex: "addressee", render: (a: string) => a.split("\n")[0] },
          { title: "Тип", dataIndex: "type", render: (t: string) => typeName[t] ?? t },
          { title: "Исх. №", dataIndex: "outgoing_number", width: 130 },
          { title: "Создано", dataIndex: "created_at", width: 120, render: (d: string) => dayjs(d).format("DD.MM.YYYY") },
          { title: "Срок ответа", width: 200, render: (_, l) => <DeadlineTag deadline={l.deadline} done={!l.is_draft} /> },
          {
            title: "Статус",
            width: 130,
            render: (_, l) => (l.is_draft ? <Tag color="orange">черновик</Tag> : <Tag color="green">утверждено</Tag>),
          },
        ]}
      />
    </Card>
  );
}
