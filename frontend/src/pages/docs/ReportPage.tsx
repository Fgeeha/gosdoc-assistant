import { ArrowLeftOutlined, DownloadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Flex, Result, Segmented, Skeleton, Space, Switch, Table, Tag, Typography } from "antd";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError } from "../../api";
import RevisionCard from "./RevisionCard";

interface Finding {
  id: number;
  kind: "npa_ref" | "content";
  severity: "critical" | "warning" | "info";
  doc_fragment: string;
  npa_ref: string;
  norm: string;
  quote: string;
  message: string;
  recommendation: string;
  user_verdict: "accepted" | "rejected" | null;
}

interface Report {
  input_name: string | null;
  summary: Record<string, number | string>;
  result_docx_file_id: number | null;
  report_docx_file_id: number | null;
  findings: Finding[];
}

type Filter = "all" | Finding["severity"];

const SEVERITY: Record<Finding["severity"], { color: string; text: string }> = {
  critical: { color: "red", text: "критично" },
  warning: { color: "orange", text: "внимание" },
  info: { color: "blue", text: "к сведению" },
};

export default function ReportPage() {
  const { id } = useParams();
  const { message } = App.useApp();
  const [report, setReport] = useState<Report | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [unratedOnly, setUnratedOnly] = useState(false);

  useEffect(() => {
    setReport(null);
    setMissing(false);
    setError("");
    // «Не найден» — только настоящий 404; сбой сервера или сети показываем как сбой.
    api<Report>(`/docs-check/jobs/${id}/report`)
      .then(setReport)
      .catch((e: Error) => (e instanceof ApiError && e.status === 404 ? setMissing(true) : setError(e.message)));
  }, [id]);

  const back = (
    <Link to="/check">
      <ArrowLeftOutlined /> К списку проверок
    </Link>
  );
  if (missing) return <Result status="404" title="Отчёт не найден" subTitle="Проверка ещё не завершена или принадлежит другому сотруднику." extra={back} />;
  if (error) return <Result status="error" title="Не удалось загрузить отчёт" subTitle={error} extra={back} />;
  if (!report) return <Skeleton active />;
  const name = report.input_name;

  const verdict = (f: Finding, v: "accepted" | "rejected") =>
    api<Finding>(`/docs-check/jobs/${id}/findings/${f.id}/verdict`, { method: "POST", json: { verdict: v } })
      .then((updated) => setReport((r) => r && { ...r, findings: r.findings.map((x) => (x.id === updated.id ? updated : x)) }))
      .catch((e: Error) => message.error(e.message));

  const { findings } = report;
  const count = (s: Finding["severity"]) => findings.filter((f) => f.severity === s).length;
  const rated = findings.filter((f) => f.user_verdict).length;
  const shown = findings.filter((f) => (filter === "all" || f.severity === filter) && (!unratedOnly || !f.user_verdict));

  return (
    <Flex vertical gap={16}>
      {back}
      <Flex justify="space-between" align="center" gap={16} wrap>
        <Typography.Title level={4} style={{ margin: 0 }}>
          Проверка № {id}
          {name && ` · ${name}`}
        </Typography.Title>
        <Space wrap>
          {report.result_docx_file_id && (
            <Button icon={<DownloadOutlined />} href={`/api/files/${report.result_docx_file_id}/content`}>
              Документ с примечаниями
            </Button>
          )}
          {report.report_docx_file_id && (
            <Button icon={<DownloadOutlined />} href={`/api/files/${report.report_docx_file_id}/content`}>
              Отчёт DOCX
            </Button>
          )}
        </Space>
      </Flex>
      <Alert type="warning" showIcon title="Черновик: замечания подготовлены автоматически и требуют проверки сотрудником." />
      <Card>
        <Flex justify="space-between" align="center" gap={16} wrap style={{ marginBottom: 16 }}>
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: `Все · ${findings.length}` },
              { value: "critical", label: `Критично · ${count("critical")}` },
              { value: "warning", label: `Внимание · ${count("warning")}` },
              { value: "info", label: `К сведению · ${count("info")}` },
            ]}
          />
          <Space size="middle" wrap>
            <Typography.Text type="secondary">
              Оценено {rated} из {findings.length}
            </Typography.Text>
            <Space>
              <Switch size="small" checked={unratedOnly} onChange={setUnratedOnly} />
              только без оценки
            </Space>
          </Space>
        </Flex>
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          scroll={{ x: 900 }}
          dataSource={shown}
          locale={{ emptyText: findings.length ? "По выбранному фильтру замечаний нет" : "Замечаний нет" }}
          expandable={{
            expandedRowRender: (f) => (
              <Flex vertical gap={4}>
                <Typography.Text type="secondary">Фрагмент документа: {f.doc_fragment}</Typography.Text>
                {f.quote && <Typography.Text>Цитата нормы: «{f.quote}»</Typography.Text>}
                {f.recommendation && <Typography.Text strong>Рекомендация: {f.recommendation}</Typography.Text>}
              </Flex>
            ),
          }}
          columns={[
            { title: "", dataIndex: "severity", width: 110, render: (s: Finding["severity"]) => <Tag color={SEVERITY[s].color}>{SEVERITY[s].text}</Tag> },
            { title: "Тип", dataIndex: "kind", width: 110, render: (k: string) => (k === "npa_ref" ? "ссылка" : "содержание") },
            { title: "Замечание", dataIndex: "message" },
            { title: "Норма", dataIndex: "norm", width: 280 },
            {
              title: "Оценка",
              width: 190,
              render: (_, f) => (
                <Space>
                  <Button size="small" type={f.user_verdict === "accepted" ? "primary" : "default"} onClick={() => verdict(f, "accepted")}>
                    верно
                  </Button>
                  <Button size="small" danger={f.user_verdict === "rejected"} onClick={() => verdict(f, "rejected")}>
                    неверно
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      </Card>
      {id && <RevisionCard jobId={id} />}
    </Flex>
  );
}
