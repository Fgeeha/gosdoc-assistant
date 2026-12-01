import { Typography } from "antd";
import type { Dayjs } from "dayjs";
import type { CSSProperties } from "react";

export interface PreviewValues {
  addressee?: string;
  outgoing_number?: string;
  date?: Dayjs | null;
  incoming_number?: string;
  incoming_date?: Dayjs | null;
  title?: string;
  greeting?: string;
  paragraphs?: string;
  closing?: string;
  attachments?: string;
  signer_position?: string;
  signer_name?: string;
  executor?: string;
  executor_phone?: string;
}

const fmt = (d?: Dayjs | null) => (d ? d.format("DD.MM.YYYY") : "");
const lines = (s?: string) => (s ?? "").split("\n").map((x) => x.trim()).filter(Boolean);

const SHEET: CSSProperties = {
  background: "#fff",
  border: "1px solid #d9dde5",
  boxShadow: "0 2px 8px rgba(0, 0, 0, 0.06)",
  // На телефоне поля листа ужимаются, чтобы текст не превращался в узкую колонку.
  padding: "clamp(16px, 6vw, 48px) clamp(16px, 7vw, 56px)",
  fontFamily: '"Times New Roman", Times, serif',
  fontSize: 17,
  lineHeight: 1.5,
  color: "#000",
};
const PARAGRAPH: CSSProperties = { margin: 0, textIndent: "1.25cm", textAlign: "justify" };

// Набросок листа по текущим значениям формы; настоящий документ собирает сервер.
export default function LetterPreview({ values }: { values: PreviewValues }) {
  const attachments = lines(values.attachments);
  const paragraphs = (values.paragraphs ?? "").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  return (
    <>
      <Typography.Paragraph type="secondary">
        Примерный вид текста. Бланк, шрифты и точные отступы — в сформированном DOCX.
      </Typography.Paragraph>
      <div style={SHEET}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "16px 32px" }}>
          <div style={{ flex: "1 1 160px" }}>
            <div>
              {fmt(values.date) || "__________"} № {values.outgoing_number || "________"}
            </div>
            {(values.incoming_number || values.incoming_date) && (
              <div>
                На № {values.incoming_number} от {fmt(values.incoming_date)}
              </div>
            )}
          </div>
          <div style={{ flex: "1 1 160px" }}>
            {lines(values.addressee).map((l, i) => (
              <div key={i}>{l}</div>
            ))}
          </div>
        </div>
        {values.title && <div style={{ marginTop: 24, maxWidth: "50%" }}>{values.title}</div>}
        {values.greeting && <div style={{ margin: "24px 0 12px", textAlign: "center" }}>{values.greeting}</div>}
        {paragraphs.map((p, i) => (
          <p key={i} style={PARAGRAPH}>
            {p}
          </p>
        ))}
        {values.closing && <p style={PARAGRAPH}>{values.closing}</p>}
        {attachments.length > 0 && (
          <div style={{ marginTop: 16 }}>
            Приложение:{" "}
            {attachments.length === 1 ? attachments[0] : attachments.map((a, i) => <div key={i}>{i + 1}. {a}</div>)}
          </div>
        )}
        <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "8px 32px", marginTop: 36 }}>
          <div>{values.signer_position || <span style={{ color: "#8c8c8c" }}>должность из настроек организации</span>}</div>
          <div>{values.signer_name}</div>
        </div>
        {(values.executor || values.executor_phone) && (
          <div style={{ marginTop: 48, fontSize: 13 }}>
            <div>{values.executor}</div>
            <div>{values.executor_phone}</div>
          </div>
        )}
      </div>
    </>
  );
}
