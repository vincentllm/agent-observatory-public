# Agent Observatory

本地优先的 Coding Agent 任务与 token 观测台。它读取 Codex、Kimi Code 等本地轨迹，归一化 input、output、cache read、cache write、工具耗时和任务边界，并提供可筛选的 Dashboard。

公开仓库只包含源码和合成示例。真实 prompt、session ID、工作目录、轨迹、SQLite、模型标注和生成快照都由 Git 忽略，完整边界见 [PRIVACY.md](PRIVACY.md)。

## 快速开始

需要 Node.js `>=22.13.0`：

```bash
npm ci
npm run dev -- --host 127.0.0.1 --port 3000
```

打开 <http://127.0.0.1:3000>。默认只显示仓库内的合成示例，不扫描主目录。

要读取本机 Codex/Kimi 轨迹并生成私有快照：

```bash
npm run collect
npm run dev -- --host 127.0.0.1 --port 3000
```

也可以使用 `npm run dev:local -- --host 127.0.0.1 --port 3000` 一次完成采集和启动。生成的 `public/observatory-data.json` 仅供本地开发服务器读取，不会被 Git 跟踪。

为防止误部署，`npm run build` 会在该本地快照存在时拒绝构建；先把它移出 `public/`，生产构建才会只包含合成示例。

如果需要接入 eval-proxy 数据，设置一个本机目录：

```bash
export EVAL_PROXY_DIR="$HOME/.local/share/eval-proxy"
```

## 可选 LLM 标注

复制 `config/llm.example.json` 为被忽略的 `config/llm.local.json`，设置 `enabled: true`，并通过配置指定的环境变量提供 API key。运行：

```bash
export OBSERVATORY_LLM_API_KEY="your-api-key"
npm run analyze -- --limit=10
```

该功能会把任务级元数据发送到你配置的兼容 OpenAI API；不会发送 raw 轨迹。默认关闭，未配置密钥时不会发起请求。

## Token 与定价用途

项目分别保存非缓存输入、输出、cache read、cache write 和 reasoning（来源支持时），因此可以把聚合结果代入供应商单价或订阅额度模型，估算实际使用结构与盈亏平衡点。它不是账单系统：供应商的计费口径、套餐限额、峰谷规则和模型价格仍需单独版本化。

`ingest/pricing.json` 可作为本地价格表起点；不要把供应商账单、账户 ID 或私有折扣提交到仓库。

## 常用命令

```bash
npm run lint                 # TypeScript / React lint
npm test                     # 构建、artifact 校验和渲染测试
python3 -m compileall -q ingest
python3 -m ingest --help
```

构建使用 Vinext/Vite 输出 Cloudflare Worker 兼容的 ESM artifact。`.openai/hosting.json` 只声明空的可选绑定，不包含凭据。

## 数据流

```text
local agent traces
  -> deterministic collectors / ingest adapters
  -> ignored local JSON or SQLite
  -> token and timing normalization
  -> local Dashboard
```

公开发布前的边界与设计说明见 [DESIGN.md](DESIGN.md)。项目使用 [MIT License](LICENSE)。
