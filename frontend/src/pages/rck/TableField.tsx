// Таблица формы: ввод строк, вставка из Excel, вычисляемые колонки — только для чтения.
import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Flex, Input, Table, Typography } from "antd";
import type { ClipboardEvent } from "react";
import type { Column, Row } from "./types";

interface Props {
  columns: Column[];
  /** Значение и обработчик передаёт Form.Item. */
  value?: Row[];
  onChange?: (rows: Row[]) => void;
  /** Строки с расчётом от сервера; нет — таблицу правили после сохранения. */
  computed?: Row[];
  /** Строки из другого документа: показываются, пока своих нет. */
  inherited?: Row[];
  disabled?: boolean;
}

const MAX_ROWS = 100;

/** Буфер Excel: ячейка с переносом строки или кавычкой взята в кавычки, кавычка внутри удвоена. */
function parseTsv(text: string): string[][] {
  const rows: string[][] = [[]];
  const cell = /(?:"((?:[^"]|"")*)"(?=[\t\n]|$)|([^\t\n]*))(\t|\n|$)/y;
  const source = text.replace(/\r\n?/g, "\n").replace(/\n$/, "");
  for (;;) {
    const m = cell.exec(source);
    if (!m) return rows;
    rows[rows.length - 1].push(m[1] !== undefined ? m[1].replace(/""/g, '"') : m[2]);
    if (!m[3]) return rows;
    if (m[3] === "\n") rows.push([]);
  }
}

export default function TableField({ columns, value = [], onChange, computed, inherited, disabled }: Props) {
  const { message } = App.useApp();
  const input = columns.filter((c) => !c.formula && c.type !== "blank");
  const visible = columns.filter((c) => c.type !== "blank");
  const borrowed = !value.length && !!inherited?.length;
  const rows = borrowed ? inherited : value;
  const pick = (row: Row) => Object.fromEntries(input.map((c) => [c.key, row[c.key] ?? ""]));

  const set = (n: number, key: string, text: string) => onChange?.(value.map((r, i) => (i === n ? { ...r, [key]: text } : r)));

  // Диапазон из Excel заполняется вправо и вниз от места вставки; обычный текст вставляется как есть.
  const paste = (e: ClipboardEvent, n: number, key: string) => {
    const text = e.clipboardData.getData("text/plain");
    if (!text.includes("\t") && !/<table/i.test(e.clipboardData.getData("text/html"))) return;
    e.preventDefault();
    const from = input.findIndex((c) => c.key === key);
    const cells = parseTsv(text);
    const next = value.map((r) => ({ ...r }));
    cells.slice(0, MAX_ROWS - n).forEach((line, i) => {
      next[n + i] ??= {};
      line.forEach((cell, j) => {
        const column = input[from + j];
        if (column) next[n + i][column.key] = cell.trim();
      });
    });
    if (n + cells.length > MAX_ROWS) message.warning(`В таблице не больше ${MAX_ROWS} строк: вставлены первые ${MAX_ROWS - n} из ${cells.length}`);
    onChange?.(next);
  };

  return (
    <Flex vertical gap={8}>
      <Table<Row>
        size="small"
        bordered
        pagination={false}
        rowKey={(_, n) => String(n)}
        dataSource={rows}
        locale={{ emptyText: "Строк пока нет" }}
        scroll={{ x: visible.reduce((sum, c) => sum + 70 + 50 * c.width, 60) }}
        columns={[
          ...visible.map((c) => ({
            key: c.key,
            title: c.label + (c.required && !c.formula ? " *" : ""),
            width: 70 + 50 * c.width,
            render: (_: unknown, row: Row, n: number) => {
              if (borrowed) return row[c.key] || "—";
              if (c.formula) return <Typography.Text type="secondary">{computed ? computed[n]?.[c.key] || "—" : "после сохранения"}</Typography.Text>;
              const common = {
                value: row[c.key] ?? "",
                disabled,
                variant: "borderless" as const,
                style: { padding: 0 },
                "aria-label": `${c.label}, строка ${n + 1}`,
                onPaste: (e: ClipboardEvent) => paste(e, n, c.key),
              };
              return c.type === "number" ? (
                <Input {...common} inputMode="decimal" onChange={(e) => set(n, c.key, e.target.value)} />
              ) : (
                <Input.TextArea {...common} autoSize={{ minRows: 1, maxRows: 8 }} onChange={(e) => set(n, c.key, e.target.value)} />
              );
            },
          })),
          ...(disabled || borrowed
            ? []
            : [
                {
                  key: "remove",
                  width: 44,
                  render: (_: unknown, __: Row, n: number) => (
                    <Button type="text" size="small" icon={<DeleteOutlined />} aria-label={`Удалить строку ${n + 1}`} onClick={() => onChange?.(value.filter((_, i) => i !== n))} />
                  ),
                },
              ]),
        ]}
      />
      {!disabled && (
        <Flex gap={12} align="center" wrap>
          {borrowed ? (
            <Button size="small" onClick={() => onChange?.(rows.map(pick))}>
              Изменить в этом документе
            </Button>
          ) : (
            <>
              <Button size="small" icon={<PlusOutlined />} disabled={value.length >= MAX_ROWS} onClick={() => onChange?.([...value, {}])}>
                Добавить строку
              </Button>
              <Typography.Text type="secondary">Можно вставить диапазон ячеек из Excel</Typography.Text>
            </>
          )}
        </Flex>
      )}
    </Flex>
  );
}
