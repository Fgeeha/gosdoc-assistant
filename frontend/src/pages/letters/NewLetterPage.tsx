import { ArrowLeftOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Flex, Form, Input, Select, Space, Spin, Upload } from "antd";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../../api";
import type { Blank, LetterDetail, LetterType } from "./types";

export default function NewLetterPage() {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [types, setTypes] = useState<LetterType[]>([]);
  const [blanks, setBlanks] = useState<Blank[]>([]);
  const [incoming, setIncoming] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();

  useEffect(() => {
    const fail = (e: Error) => message.error(e.message);
    api<LetterType[]>("/letters/types").then(setTypes).catch(fail);
    api<Blank[]>("/letter-blanks").then(setBlanks).catch(fail);
  }, [message]);

  const create = async () => {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const letter = await api<LetterDetail>("/letters", {
        method: "POST",
        json: {
          type: v.type,
          description: v.description ?? "",
          addressee: v.addressee ?? "",
          blank_id: v.blank_id ?? null,
          incoming_file_id: incoming,
          requisites: {
            incoming_number: v.incoming_number ?? "",
            incoming_date: v.incoming_date ? v.incoming_date.format("YYYY-MM-DD") : null,
          },
        },
      });
      navigate(`/letters/${letter.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Flex vertical gap={16}>
      <Link to="/letters">
        <ArrowLeftOutlined /> К списку писем
      </Link>
      {/* Черновик готовится одним запросом; поля блокируются, чтобы правки не потерялись при переходе к письму. */}
      <Spin spinning={busy} description="Готовим черновик письма — это может занять около минуты">
        <Card title="Новое письмо">
          <Form form={form} layout="vertical" initialValues={{ type: "citizen_reply" }}>
            <Space wrap align="start" size="large">
              <Form.Item name="type" label="Тип письма" rules={[{ required: true }]}>
                <Select style={{ width: 320 }} options={types.map((t) => ({ value: t.id, label: t.name }))} />
              </Form.Item>
              <Form.Item name="blank_id" label="Бланк">
                <Select allowClear style={{ width: 260 }} placeholder="встроенный по ГОСТ" options={blanks.map((b) => ({ value: b.id, label: b.name }))} />
              </Form.Item>
              <Form.Item label="Входящее письмо (DOCX, PDF, TXT)">
                <Upload
                  maxCount={1}
                  accept=".docx,.pdf,.txt"
                  onRemove={() => setIncoming(null)}
                  customRequest={(opt) => {
                    const body = new FormData();
                    body.append("file", opt.file as File);
                    api<{ id: number }>("/files", { method: "POST", body })
                      .then((f) => {
                        setIncoming(f.id);
                        opt.onSuccess?.(f);
                      })
                      .catch((e) => {
                        message.error(e.message);
                        opt.onError?.(e);
                      });
                  }}
                >
                  <Button>Загрузить</Button>
                </Upload>
              </Form.Item>
              <Form.Item name="incoming_number" label="Вх. номер">
                <Input style={{ width: 140 }} />
              </Form.Item>
              <Form.Item name="incoming_date" label="Дата регистрации входящего" extra="Для обращений граждан от неё считается срок ответа">
                <DatePicker format="DD.MM.YYYY" />
              </Form.Item>
            </Space>
            <Form.Item name="addressee" label="Адресат (каждая строка — отдельной строкой реквизита)">
              <Input.TextArea rows={3} placeholder={"Петрову П.П.\nул. Садовая, д. 1, кв. 2,\nг. Энск, 123456"} />
            </Form.Item>
            <Form.Item name="description" label="Что нужно ответить или запросить">
              <Input.TextArea rows={4} />
            </Form.Item>
            <Space>
              <Button type="primary" onClick={create}>
                Подготовить черновик
              </Button>
              <Button onClick={() => navigate("/letters")}>Отмена</Button>
            </Space>
          </Form>
        </Card>
      </Spin>
    </Flex>
  );
}
