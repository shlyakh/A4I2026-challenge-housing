import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const dist = join(root, "dist");
const agentMode = process.env.FRONTEND_AGENT_MODE;
if (agentMode && agentMode !== "adk") throw new Error("FRONTEND_AGENT_MODE must be adk or unset.");
const stage = mkdtempSync(join(root, ".build-"));
const css = join(stage, "assets", "app.css");

try {
  mkdirSync(dirname(css), { recursive: true });
  execFileSync("tailwindcss", ["-i", "src/tailwind.css", "-o", css, "--minify"], { cwd: root, stdio: "inherit" });
  const html = readFileSync(join(root, "index.html"), "utf8");
  const sheet = 'href="./src/styles.css"';
  if (!html.includes(sheet)) throw new Error("The frontend stylesheet link is missing.");
  let index = html.replace(sheet, 'href="./assets/app.css"');
  if (agentMode === "adk") index = index.replace("<head>", '<head>\n    <meta name="housing-agent-mode" content="adk">');
  writeFileSync(join(stage, "index.html"), index);

  cpSync(join(root, "src"), join(stage, "src"), { recursive: true, filter: (file) => !file.endsWith(".css") });

  rmSync(dist, { recursive: true, force: true });
  renameSync(stage, dist);
} finally {
  rmSync(stage, { recursive: true, force: true });
}
