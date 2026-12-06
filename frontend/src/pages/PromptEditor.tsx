import { Button, Input, Popconfirm, Space, Typography } from "antd";

// Системная часть промпта организации: правка, отмена, сброс к стандартному.
export interface Prompt {
  type: string;
  name: string;
  default: string;
  system: string;
  custom: boolean;
  version: string;
}

interface Props {
  prompt: Prompt;
  draft: string;
  onDraft: (text: string) => void;
  onSave: () => void;
  onReset: () => void;
}

export default function PromptEditor({ prompt, draft, onDraft, onSave, onReset }: Props) {
  const dirty = draft !== prompt.system;
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Input.TextArea autoSize={{ minRows: 6, maxRows: 20 }} maxLength={8000} showCount value={draft} onChange={(e) => onDraft(e.target.value)} />
      <Space wrap>
        <Button type="primary" disabled={!dirty || !draft.trim()} onClick={onSave}>
          Сохранить
        </Button>
        <Button disabled={!dirty} onClick={() => onDraft(prompt.system)}>
          Отменить правку
        </Button>
        <Popconfirm title="Вернуть стандартный промпт?" disabled={!prompt.custom} onConfirm={onReset}>
          <Button danger disabled={!prompt.custom}>
            Сбросить к стандартному
          </Button>
        </Popconfirm>
        <Typography.Text type="secondary">версия: {prompt.version}</Typography.Text>
      </Space>
    </Space>
  );
}
