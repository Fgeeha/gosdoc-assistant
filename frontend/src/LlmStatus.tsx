import { CheckCircleOutlined, WarningOutlined } from "@ant-design/icons";
import { Alert, Tag, theme, Tooltip } from "antd";

const DOWN = "Нейросеть недоступна";
const UP = "Нейросеть доступна";
const HINT = "Проверка документов, письма и другие функции с нейросетью могут не работать. Попробуйте позже.";

/** Статус модели; compact — только значок с подсказкой. */
export default function LlmStatus({ available, compact }: { available: boolean; compact?: boolean }) {
  const { token } = theme.useToken();
  if (compact) {
    const Icon = available ? CheckCircleOutlined : WarningOutlined;
    return (
      <Tooltip title={available ? UP : `${DOWN}. ${HINT}`} placement="right">
        <Icon role="status" aria-label={available ? UP : DOWN} tabIndex={0} style={{ color: available ? token.colorSuccess : token.colorWarning, fontSize: 18, padding: 8 }} />
      </Tooltip>
    );
  }
  if (available) return <Tag role="status" color="success" icon={<CheckCircleOutlined />} style={{ margin: "12px 24px 0" }}>{UP}</Tag>;
  return <Alert type="warning" showIcon role="status" title={DOWN} description={<span style={{ fontSize: 12 }}>{HINT}</span>} style={{ margin: "12px 16px", padding: "8px 12px" }} />;
}
