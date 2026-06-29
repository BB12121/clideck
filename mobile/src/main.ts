import { createCliDeckMobileApp } from "./app";
import "./styles.css";

const root = document.getElementById("app");

if (!root) {
  throw new Error("Missing #app root");
}

void createCliDeckMobileApp(root).start().catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  root.innerHTML = `
    <main class="startup">
      <section class="brand">
        <h1>CliDeck</h1>
        <p>CliDeck failed to start.</p>
      </section>
      <p class="error" role="alert">${escapeHtml(message)}</p>
    </main>`;
});

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => HTML_ESCAPE[char] ?? char);
}

const HTML_ESCAPE: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};
