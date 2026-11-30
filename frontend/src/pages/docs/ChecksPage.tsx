import { InboxOutlined } from "@ant-design/icons";
import { App, Card, Flex, Table, Tag, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../../api";

export interface CheckJob {
  id: number;
  status: "queued" | "running" | "done" | "failed";
  input_file_id: number | null;
  input_name: string | null;
  result: { report_id?: number; findings?: number; critical?: number; refs_total?: number };
  error: string | null;
  created_at: string;
}

export const CHECK_STATUS: Record<CheckJob["status"], { color: string; text: string }> = {
  queued: { color: "default", text: "в очереди" },
  running: { color: "processing", text: "проверяется" },
  done: { color: "success", text: "готово" },
  failed: { color: "error", text: "ошибка" },
};

export default function ChecksPage() {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [jobs, setJobs] = useState<CheckJob[] | null>(null);
  const fail = useCallback((e: Error) => message.error(e.message), [message]);
  const load = useCallback(() => api<CheckJob[]>("/docs-check/jobs").then(setJobs).catch(fail), [fail]);
  useEffect(() => {
    load();
  }, [load]);

  const pending = jobs?.some((j) => j.status === "queued" || j.status === "running");
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [pending, load]);

  return (
    <Flex vertical gap={24}>
      <Card>
        <Upload.Dragger
          multiple
          accept=".docx,.odt,.pdf,.txt,.html"
          showUploadList={false}
          customRequest={(opt) => {
            const file = opt.file as File;
            const body = new FormData();
            body.append("file", file);
            api<{ id: number }>("/files", { method: "POST", body })
              .then((f) => api("/docs-check/jobs", { method: "POST", json: { file_ids: [f.id] } }))
              .then(() => {
                message.success(`Проверка «${file.name}» запущена`);
                load();
              })
              .catch(fail);
          }}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">Перетащите документы сюда или нажмите, чтобы выбрать</p>
          <p className="ant-upload-hint">
            DOCX, ODT, PDF (в том числе сканы), TXT. Проверяются ссылки на НПА (утратил силу, устаревшая редакция, неверная
            дата или статья) и соответствие содержания нормам — только с дословной цитатой нормы.
          </p>
        </Upload.Dragger>
      </Card>

      <Card title="Мои проверки">
        <Table
          rowKey="id"
          size="small"
          scroll={{ x: 760 }}
          loading={jobs === null}
          dataSource={jobs ?? []}
          locale={{ emptyText: "Проверок пока нет — загрузите первый документ выше" }}
          onRow={(j) => (j.status === "done" ? { onClick: () => navigate(`/check/${j.id}`), style: { cursor: "pointer" } } : {})}
          columns={[
            { title: "№", dataIndex: "id", width: 70 },
            {
              title: "Документ",
              render: (_, j) => {
                const name = j.input_name ?? "файл удалён";
                if (j.status === "done") return <Link to={`/check/${j.id}`}>{name}</Link>;
                return (
                  <Flex vertical>
                    {name}
                    {j.status === "failed" && <Typography.Text type="danger">{j.error}</Typography.Text>}
                  </Flex>
                );
              },
            },
            { title: "Запущено", dataIndex: "created_at", width: 160, render: (d: string) => dayjs(d).format("DD.MM.YYYY HH:mm") },
            {
              title: "Состояние",
              width: 140,
              render: (_, j) => <Tag color={CHECK_STATUS[j.status].color}>{CHECK_STATUS[j.status].text}</Tag>,
            },
            {
              title: "Замечания",
              width: 220,
              render: (_, j) =>
                j.status === "done" && (
                  <Flex gap={8} align="center">
                    {j.result.findings ?? 0}
                    {!!j.result.critical && <Tag color="red">критичных {j.result.critical}</Tag>}
                  </Flex>
                ),
            },
          ]}
        />
      </Card>
    </Flex>
  );
}
