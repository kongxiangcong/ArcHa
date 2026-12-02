import React from "react";
import { createRoot } from "react-dom/client";
import "./prototype-workbench/fixture"; // PROTOTYPE — no-op unless ?fixture
import App from "./App";
import "./styles.css";
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
