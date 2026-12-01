import { App as AntApp } from "antd";
import dayjs from "dayjs";
import "dayjs/locale/ru";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import App from "./App";
import "./mobile.css";
import { ModeProvider } from "./theme";

dayjs.locale("ru");

// Data router нужен ради useBlocker: предупреждение о несохранённых правках письма.
const router = createBrowserRouter([{ path: "*", element: <App /> }]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ModeProvider>
      <AntApp>
        <RouterProvider router={router} />
      </AntApp>
    </ModeProvider>
  </StrictMode>,
);
