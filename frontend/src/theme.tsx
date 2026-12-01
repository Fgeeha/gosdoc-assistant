import { MoonOutlined, SunOutlined } from "@ant-design/icons";
import { Button, ConfigProvider, theme as antdTheme, type ThemeConfig } from "antd";
import ruRU from "antd/locale/ru_RU";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type Mode = "light" | "dark";

const STORAGE_KEY = "gosdoc-theme";
const BG_LIGHT = "#f3f5f8";
const BG_DARK = "#0f1115";

// Без сохранённого выбора — светлая тема; хранилище может быть недоступно (приватный режим).
function loadMode(): Mode {
  try {
    return localStorage.getItem(STORAGE_KEY) === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function saveMode(mode: Mode): void {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // выбор просто не переживёт перезагрузку
  }
}

function themeConfig(mode: Mode): ThemeConfig {
  const dark = mode === "dark";
  // Фирменный тёмно-синий на тёмном фоне не читается — в тёмной теме он светлее.
  const primary = dark ? "#4f8fdb" : "#1d4f91";
  return {
    algorithm: dark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      fontSize: 15,
      colorPrimary: primary,
      colorLink: primary,
      borderRadius: 8,
      colorBgLayout: dark ? BG_DARK : BG_LIGHT,
    },
    components: {
      Layout: {
        headerBg: dark ? "#16181d" : "#ffffff",
        siderBg: dark ? "#16181d" : "#ffffff",
        // Sider с theme="light" берёт фон из lightSiderBg, а не из siderBg.
        lightSiderBg: dark ? "#16181d" : "#ffffff",
        headerPadding: "0 24px",
        headerHeight: 56,
      },
      Menu: { itemBorderRadius: 8, groupTitleFontSize: 12, itemBg: "transparent" },
    },
  };
}

const ModeContext = createContext<{ mode: Mode; toggle: () => void }>({ mode: "light", toggle: () => {} });

export function ModeProvider({ children }: { children: ReactNode }) {
  const [mode, setMode] = useState<Mode>(loadMode);
  useEffect(() => {
    saveMode(mode);
    // Фон страницы за пределами разметки antd (загрузка, прокрутка за край, экран смены пароля)
    // и системные элементы браузера (полосы прокрутки, автозаполнение) — в цвет темы.
    const root = document.documentElement;
    root.style.colorScheme = mode;
    root.style.background = mode === "dark" ? BG_DARK : BG_LIGHT;
  }, [mode]);
  const value = useMemo(() => ({ mode, toggle: () => setMode((m) => (m === "dark" ? "light" : "dark")) }), [mode]);
  return (
    <ModeContext.Provider value={value}>
      <ConfigProvider locale={ruRU} theme={themeConfig(mode)}>
        {children}
      </ConfigProvider>
    </ModeContext.Provider>
  );
}

export function ThemeToggle() {
  const { mode, toggle } = useContext(ModeContext);
  const label = mode === "dark" ? "Светлая тема" : "Тёмная тема";
  return (
    <Button
      type="text"
      icon={mode === "dark" ? <SunOutlined /> : <MoonOutlined />}
      onClick={toggle}
      aria-label={label}
      title={label}
    />
  );
}
