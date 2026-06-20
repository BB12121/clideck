import { createCliDeckMobileApp } from "./app";
import "./styles.css";

const root = document.getElementById("app");

if (!root) {
  throw new Error("Missing #app root");
}

void createCliDeckMobileApp(root).start();
