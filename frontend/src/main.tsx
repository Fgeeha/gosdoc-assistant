import { App as AntApp, ConfigProvider } from "antd";
import ruRU from "antd/locale/ru_RU";
import dayjs from "dayjs";
import "dayjs/locale/ru";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import App from "./App";
import "./mobile.css";

dayjs.locale("ru");

// Data router нужен ради useBlocker: предупреждение о несохранённых правках письма.
const router = createBrowserRouter([{ path: "*", element: <App /> }]);

const theme = {
  token: {
    fontSize: 15,
    colorPrimary: "#1d4f91",
    colorLink: "#1d4f91",
    borderRadius: 8,
    colorBgLayout: "#f3f5f8",
  },
  components: {
    Layout: { headerBg: "#ffffff", siderBg: "#ffffff", headerPadding: "0 24px", headerHeight: 56 },
    Menu: { itemBorderRadius: 8, groupTitleFontSize: 12 },
  },
};

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ConfigProvider locale={ruRU} theme={theme}>
      <AntApp>
        <RouterProvider router={router} />
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
);
