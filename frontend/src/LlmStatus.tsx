import { WarningOutlined } from "@ant-design/icons";
import { Alert, theme, Tooltip } from "antd";

const TITLE = "Нейросеть недоступна";
const HINT = "Проверка документов, письма и другие функции с нейросетью могут не работать. Попробуйте позже.";

/** Предупреждение о недоступной модели; compact — только значок с подсказкой. */
export default function LlmStatus({ compact }: { compact?: boolean }) {
  const { token } = theme.useToken();
  if (compact) {
    return (
      <Tooltip title={`${TITLE}. ${HINT}`} placement="right">
        <WarningOutlined role="status" aria-label={TITLE} tabIndex={0} style={{ color: token.colorWarning, fontSize: 18, padding: 8 }} />
      </Tooltip>
    );
  }
  return <Alert type="warning" showIcon role="status" title={TITLE} description={<span style={{ fontSize: 12 }}>{HINT}</span>} style={{ margin: "12px 16px", padding: "8px 12px" }} />;
}
