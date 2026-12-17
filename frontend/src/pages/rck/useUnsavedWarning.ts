import { App } from "antd";
import { useEffect } from "react";
import { useBlocker } from "react-router-dom";

/** Предупреждение о несохранённых правках при уходе со страницы. */
export function useUnsavedWarning(dirty: boolean) {
  const { modal } = App.useApp();
  const blocker = useBlocker(dirty);
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    modal.confirm({
      title: "Есть несохранённые правки",
      content: "Если уйти со страницы, они будут потеряны.",
      okText: "Уйти без сохранения",
      cancelText: "Остаться",
      onOk: () => blocker.proceed(),
      onCancel: () => blocker.reset(),
    });
  }, [blocker, modal]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
}
