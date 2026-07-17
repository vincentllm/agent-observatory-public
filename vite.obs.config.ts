// 本层（ingest/sqlite 归一数据）的独立实例配置：复用基础 vite 配置，
// 仅用中间件把 /observatory-data.json 指向 data/web/ 下由
// `python3 -m ingest --export-web` 生成的快照，不改动任何共享文件。
// 用法：npx vite --config vite.obs.config.ts --host 127.0.0.1 --port 3001
import { createReadStream, existsSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig } from "vite";
import baseConfig from "./vite.config";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SNAPSHOT = path.join(__dirname, "data", "web", "observatory-data.json");

export default defineConfig(async (env) => {
  const base = typeof baseConfig === "function" ? await baseConfig(env) : baseConfig;
  return mergeConfig(base, {
    plugins: [
      {
        name: "obs-snapshot-override",
        configureServer(server) {
          server.middlewares.use((req, res, next) => {
            const url = (req.url ?? "").split("?")[0];
            if (url !== "/observatory-data.json" || !existsSync(SNAPSHOT)) {
              next();
              return;
            }
            res.setHeader("content-type", "application/json; charset=utf-8");
            res.setHeader("content-length", statSync(SNAPSHOT).size);
            res.setHeader("cache-control", "no-store");
            createReadStream(SNAPSHOT).pipe(res);
          });
        },
      },
    ],
  });
});
