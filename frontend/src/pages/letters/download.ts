// Скачивание файлов писем: сохранённых в хранилище и собираемых на лету.

function save(href: string, filename: string): void {
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.click();
}

/** Файл из хранилища; имя задаёт сервер. */
export function downloadFile(fileId: number): void {
  save(`/api/files/${fileId}/content`, "");
}

/** DOCX письма без сохранения. api() разбирает ответ как JSON, а здесь файл — поэтому fetch напрямую. */
export async function downloadSandboxDocx(payload: unknown, filename: string): Promise<void> {
  const res = await fetch("/api/letters/sandbox/docx", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`Ошибка сервера (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  save(url, filename);
  URL.revokeObjectURL(url);
}
