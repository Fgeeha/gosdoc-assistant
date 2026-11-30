import { Tag } from "antd";
import dayjs from "dayjs";

export const fmtDate = (d: string | null) => (d ? dayjs(d).format("DD.MM.YYYY") : "—");

// Остаток срока в рабочих днях, как его посчитал сервер.
export function DaysLeftTag({ days }: { days: number | null }) {
  if (days === null) return null;
  if (days < 0) return <Tag color="red">просрочено на {-days} дн.</Tag>;
  return <Tag color={days <= 5 ? "orange" : "green"}>осталось {days} дн.</Tag>;
}

// Цвет — по календарным дням; точный остаток в рабочих днях считает сервер и показывает редактор письма.
export function DeadlineTag({ deadline, done }: { deadline: string | null; done?: boolean }) {
  if (!deadline) return <>—</>;
  if (done) return <>{fmtDate(deadline)}</>;
  const days = dayjs(deadline).startOf("day").diff(dayjs().startOf("day"), "day");
  if (days < 0) return <Tag color="red">{fmtDate(deadline)} · просрочено</Tag>;
  return <Tag color={days <= 5 ? "orange" : "default"}>{fmtDate(deadline)}</Tag>;
}
