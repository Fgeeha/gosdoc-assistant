import {
  AuditOutlined,
  BankOutlined,
  BookOutlined,
  DownOutlined,
  ExperimentOutlined,
  FileSearchOutlined,
  HomeOutlined,
  MailOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  ProjectOutlined,
  SolutionOutlined,
  TableOutlined,
  TeamOutlined,
  UserOutlined,
} from "@ant-design/icons";
import { Button, Dropdown, Layout, Menu, Result, Spin, Tag, theme, Typography } from "antd";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, ApiError, type Me } from "./api";
import LlmStatus from "./LlmStatus";
import AuditPage from "./pages/AuditPage";
import ChangePasswordPage from "./pages/ChangePasswordPage";
import HomePage from "./pages/HomePage";
import LoginPage from "./pages/LoginPage";
import ActPage from "./pages/docs/ActPage";
import ChecksPage from "./pages/docs/ChecksPage";
import NpaPage from "./pages/docs/NpaPage";
import ReportPage from "./pages/docs/ReportPage";
import AppealReplyPage from "./pages/letters/AppealReplyPage";
import LetterEditor from "./pages/letters/LetterEditor";
import LettersPage from "./pages/letters/LettersPage";
import NewLetterPage from "./pages/letters/NewLetterPage";
import SandboxPage from "./pages/letters/SandboxPage";
import OrganizationPage from "./pages/OrganizationPage";
import RckDocumentPage from "./pages/rck/DocumentPage";
import RckProjectPage from "./pages/rck/ProjectPage";
import RckProjectsPage from "./pages/rck/ProjectsPage";
import TablesPage from "./pages/tables/TablesPage";
import UsersPage from "./pages/UsersPage";
import { ThemeToggle } from "./theme";

interface Models {
  llm_model: string;
  embeddings_model: string;
  version: string;
}

interface Section {
  key: string;
  title: string;
  icon: ReactNode;
}

const WORK: Section[] = [
  { key: "/", title: "Главная", icon: <HomeOutlined /> },
  { key: "/check", title: "Проверка документов", icon: <FileSearchOutlined /> },
  { key: "/appeal-reply", title: "Ответ на обращение", icon: <SolutionOutlined /> },
  { key: "/letters", title: "Письма", icon: <MailOutlined /> },
  { key: "/letters-sandbox", title: "Тест писем", icon: <ExperimentOutlined /> },
  { key: "/tables", title: "Таблицы", icon: <TableOutlined /> },
  { key: "/npa", title: "Нормативная база", icon: <BookOutlined /> },
];
const RCK: Section = { key: "/rck", title: "Проекты РЦК", icon: <ProjectOutlined /> };
const ADMIN: Section[] = [
  { key: "/admin/users", title: "Пользователи", icon: <TeamOutlined /> },
  { key: "/admin/organization", title: "Организация", icon: <BankOutlined /> },
  { key: "/admin/audit", title: "Журнал действий", icon: <AuditOutlined /> },
];
const EXTRA_TITLES: Record<string, string> = { "/password": "Смена пароля" };

const toItems = (sections: Section[]) =>
  sections.map((s) => ({ key: s.key, icon: s.icon, label: <Link to={s.key}>{s.title}</Link> }));

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [narrow, setNarrow] = useState(false);
  const [models, setModels] = useState<Models | null>(null);
  const [llmUp, setLlmUp] = useState<boolean | null>(null); // null — неизвестно
  // При каждом открытии меню развёрнуто; свернуть можно кнопкой в шапке.
  const [collapsed, setCollapsed] = useState(false);
  const { pathname } = useLocation();
  const { token } = theme.useToken();
  const navigate = useNavigate();

  const reload = useCallback(() => {
    api<Me>("/auth/me")
      .then(setMe)
      .catch((e) => (e instanceof ApiError && e.status === 401 ? setMe(null) : Promise.reject(e)));
  }, []);
  useEffect(reload, [reload]);
  // На узком экране меню открывается поверх рабочей области — после перехода убираем его.
  useEffect(() => {
    if (narrow) setCollapsed(true);
  }, [pathname, narrow]);

  const isAdmin = !!me?.roles.includes("sys_admin");
  useEffect(() => {
    if (!isAdmin) return;
    // Подпись справочная: если не загрузилась, меню просто остаётся без неё.
    api<Models>("/admin/models").then(setModels, () => setModels(null));
  }, [isAdmin]);

  const ready = !!me && !me.must_change_password;
  // Только при загрузке и переходах, без таймера: фоновые запросы бесконечно продлевали бы
  // сессию. Частоту обращений к самой модели ограничивает сервер.
  useEffect(() => {
    if (!ready) return;
    api<{ available: boolean | null }>("/status/llm").then((s) => setLlmUp(s.available), () => {});
  }, [ready, pathname]);

  if (me === undefined) return <Spin fullscreen />;
  if (me === null) return <LoginPage onLogin={setMe} />;
  if (me.must_change_password) return <ChangePasswordPage forced onDone={() => setMe(null)} />;

  const isRck = me.roles.includes("rck_pm") || me.roles.includes("manager");
  const work = isRck ? [...WORK, RCK] : WORK;
  const sections = isAdmin ? [...work, ...ADMIN] : work;
  // Вложенные адреса (/letters/12, /check/7) подсвечивают свой раздел.
  const current = sections.find((s) => s.key !== "/" && (pathname === s.key || pathname.startsWith(`${s.key}/`))) ?? (pathname === "/" ? WORK[0] : undefined);

  const toggleMenu = () => setCollapsed((c) => !c);

  const logout = async () => {
    await api("/auth/logout", { method: "POST" });
    setMe(null);
  };

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Layout.Sider
        theme="light"
        width={248}
        breakpoint="md"
        collapsible
        trigger={null}
        collapsed={collapsed}
        collapsedWidth={narrow ? 0 : 64}
        onBreakpoint={(broken) => {
          setNarrow(broken);
          setCollapsed(broken);
        }}
        // На узком экране меню выезжает шторкой поверх рабочей области, а не сжимает её.
        style={{
          borderInlineEnd: `1px solid ${token.colorBorderSecondary}`,
          ...(narrow && { position: "fixed", insetBlock: 0, insetInlineStart: 0, zIndex: 1001, overflowY: "auto" }),
        }}
      >
        <Link to="/" style={{ display: "block", padding: collapsed ? "16px 0 12px" : "16px 24px 12px", textAlign: collapsed ? "center" : undefined, overflow: "hidden" }}>
          <Typography.Text strong style={{ fontSize: 18, whiteSpace: "nowrap" }}>
            {collapsed ? "ГД" : "ГосДок Ассистент"}
          </Typography.Text>
        </Link>
        <Menu
          mode="inline"
          selectedKeys={current ? [current.key] : []}
          style={{ borderInlineEnd: "none", padding: collapsed ? 0 : "0 8px" }}
          items={[
            ...toItems(work),
            // В свёрнутом меню подпись группы не помещается — вместо неё разделитель.
            ...(isAdmin && collapsed ? [{ type: "divider" as const }, ...toItems(ADMIN)] : []),
            ...(isAdmin && !collapsed ? [{ type: "group" as const, label: "Администрирование", children: toItems(ADMIN) }] : []),
          ]}
        />
        {/* Администратор видит статус всегда, остальные — только сбой. */}
        {(llmUp === false || (isAdmin && llmUp)) && !(narrow && collapsed) && (
          <div style={{ textAlign: collapsed ? "center" : undefined }}>
            <LlmStatus available={llmUp} compact={collapsed} />
          </div>
        )}
        {isAdmin && !collapsed && models && (
          <div style={{ padding: "12px 24px" }}>
            <Typography.Text
              type="secondary"
              ellipsis
              title={`Модель: ${models.llm_model}\nЭмбеддинги: ${models.embeddings_model}`}
              style={{ display: "block", fontSize: 12, marginBottom: 6 }}
            >
              Модель: {models.llm_model}
            </Typography.Text>
            <Tag title="Версия сервера">v{models.version}</Tag>
          </div>
        )}
      </Layout.Sider>
      {narrow && !collapsed && (
        <div role="presentation" onClick={toggleMenu} style={{ position: "fixed", inset: 0, zIndex: 1000, background: "rgba(0, 0, 0, 0.45)" }} />
      )}
      <Layout>
        <Layout.Header style={{ display: "flex", alignItems: "center", gap: 8, borderBottom: `1px solid ${token.colorBorderSecondary}`, paddingInlineStart: 12 }}>
          <Button
            type="text"
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={toggleMenu}
            aria-label={collapsed ? "Развернуть меню" : "Свернуть меню"}
            title={collapsed ? "Развернуть меню" : "Свернуть меню"}
          />
          <Typography.Title level={4} style={{ margin: 0, flex: 1 }} ellipsis>
            {current?.title ?? EXTRA_TITLES[pathname] ?? ""}
          </Typography.Title>
          {/* На телефоне меню скрыто — предупреждение остаётся в шапке. */}
          {llmUp === false && narrow && <LlmStatus available={false} compact />}
          <ThemeToggle />
          <Dropdown
            trigger={["click"]}
            menu={{
              items: [
                { key: "password", label: "Сменить пароль", onClick: () => navigate("/password") },
                { type: "divider" },
                { key: "logout", label: "Выйти", onClick: logout },
              ],
            }}
          >
            <Button type="text" icon={<UserOutlined />} title={me.full_name}>
              {!narrow && me.full_name} <DownOutlined style={{ fontSize: 10 }} />
            </Button>
          </Dropdown>
        </Layout.Header>
        <Layout.Content style={{ padding: narrow ? 12 : 24, maxWidth: 1280, width: "100%", margin: "0 auto" }}>
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/tables" element={<TablesPage />} />
            <Route path="/check" element={<ChecksPage />} />
            <Route path="/check/:id" element={<ReportPage />} />
            <Route path="/npa" element={<NpaPage me={me} />} />
            <Route path="/npa/:id" element={<ActPage />} />
            <Route path="/appeal-reply" element={<AppealReplyPage />} />
            <Route path="/letters" element={<LettersPage />} />
            <Route path="/letters/new" element={<NewLetterPage />} />
            <Route path="/letters/:id" element={<LetterEditor me={me} />} />
            <Route path="/letters-sandbox" element={<SandboxPage />} />
            {isRck && <Route path="/rck" element={<RckProjectsPage me={me} />} />}
            {isRck && <Route path="/rck/:id" element={<RckProjectPage />} />}
            {isRck && <Route path="/rck/documents/:id" element={<RckDocumentPage />} />}
            <Route path="/password" element={<ChangePasswordPage onDone={() => setMe(null)} />} />
            {isAdmin && <Route path="/admin/users" element={<UsersPage me={me} />} />}
            {isAdmin && <Route path="/admin/audit" element={<AuditPage />} />}
            {isAdmin && <Route path="/admin/organization" element={<OrganizationPage />} />}
            <Route path="/404" element={<Result status="404" title="Страница не найдена" />} />
            <Route path="*" element={<Navigate to="/404" replace />} />
          </Routes>
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
