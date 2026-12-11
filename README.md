# Market Alert Dashboard | 市场预警看板

A local-first market monitoring dashboard with a WeChat Mini Program companion. It collects market news and quotes, tracks watchlists and alerts, and provides charts, historical replay, and simulated trading.

面向本地运行的市场监控看板，并提供微信小程序配套入口。项目采集市场新闻与行情，管理自选和预警，并提供图表、历史回放及模拟交易功能。

> **Project status / 项目状态:** The local project has a V5 verification report. Coverage, known gaps, and items not yet accepted are documented in `data/audit-v5/核验报告.md`. Public hosting, official Mini Program release, and real-device acceptance are not claimed as complete.
>
> **项目进度：** 本地项目已有 V5 核验报告，覆盖范围、缺口和未验收事项见 `data/audit-v5/核验报告.md`。公开托管、微信小程序正式发布和真机验收尚未完成。

## Features | 功能

- **News timeline:** News ordered by original publication time, Chinese title and summary support, market impact analysis, and historical-data backfill labeling.
- **新闻时间线：** 按原始发布时间排序，支持中文标题与摘要、市场影响分析，并将历史数据补录单独标注。
- **Multi-market quotes and charts:** A-shares, Hong Kong, US equities, crypto, futures, and US options, with multiple candle intervals and technical indicators.
- **多市场行情与图表：** 覆盖 A 股、港股、美股、加密资产、期货和美股期权，支持多种 K 线周期及技术指标。
- **Watchlists and monitoring:** Track selected instruments and macro markets; quote freshness depends on the data source and instrument.
- **自选与监控：** 跟踪自选标的和宏观市场；行情时效取决于数据源及具体品种。
- **Replay and paper trading:** Review available historical candles and simulate trades against replay data or the latest locally available quote.
- **历史回放与模拟交易：** 回看已加载的历史 K 线，并使用回放数据或本地最新可用行情模拟交易。
- **Sector boards:** Search concept and industry boards and inspect constituents, quote timestamps, and sources.
- **板块排行：** 搜索概念和行业板块，查看成分、报价时间及来源。
- **WeChat Mini Program companion:** Supports local development and LAN preview workflows; production use requires separately configured HTTPS hosting and Mini Program credentials.
- **微信小程序配套入口：** 支持本地开发与局域网预览；正式使用需要另行配置 HTTPS 服务及小程序凭证。

## Run locally | 本地运行

Requirements: Windows 64-bit and Python 3.12 for the documented desktop workflow.

环境要求：文档所述桌面流程使用 Windows 64 位及 Python 3.12。

1. Double-click `start.cmd`.
2. Open [http://127.0.0.1:8787/](http://127.0.0.1:8787/) if the browser does not open automatically.
3. Keep the process window running while using the dashboard. Press Ctrl+C in that window to stop it.

1. 双击 `start.cmd`。
2. 若浏览器没有自动打开，请访问 [http://127.0.0.1:8787/](http://127.0.0.1:8787/)。
3. 使用看板期间请保持进程窗口运行；在该窗口按 Ctrl+C 可停止服务。

Local watchlists, rules, alerts, and recently fetched data are stored in `data/dashboard.sqlite3`.

本地自选、规则、告警及最近获取的数据保存在 `data/dashboard.sqlite3`。

## Project layout | 项目结构

- `app.py`, `engine.py`, `providers.py`: application entry point, monitoring engine, and data providers.
- `web/`, `static/`: dashboard web interface and static assets.
- `miniprogram/`: WeChat Mini Program client.
- `tests/`: unit and integration checks.
- `data/audit-v5/核验报告.md`: V5 verification scope, results, and limitations.
- `上线准备.md`: deployment preparation notes.

- `app.py`、`engine.py`、`providers.py`：应用入口、监控引擎和数据提供方。
- `web/`、`static/`：看板网页及静态资源。
- `miniprogram/`：微信小程序客户端。
- `tests/`：单元及集成检查。
- `data/audit-v5/核验报告.md`：V5 核验范围、结果和限制。
- `上线准备.md`：上线准备说明。

## Verification | 验证

Run the Python test suite:

运行 Python 测试：

```powershell
python -B -m unittest discover -s tests -p "test_*.py" -v
```

Optional checks documented by the project include browser smoke tests, Mini Program logic checks (Node.js required), and phone-connection checks. See the existing project README and verification report for commands and scope.

项目还记录了浏览器冒烟测试、小程序逻辑检查（需要 Node.js）及手机连接检查。具体命令与范围请参阅项目现有说明和核验报告。

## Data and deployment notes | 数据与部署说明

Market data availability and freshness vary by provider, asset, and session. Reference or delayed quotes should not be interpreted as live quotes. The dashboard is for monitoring and simulation; simulated trades do not represent executed orders.

行情可用性及时效因数据提供方、资产和交易时段而异。参考或延迟行情不应视为实时行情。看板用于监控与模拟，模拟成交不代表真实订单。

Authorized integrations can use the documented ingestion endpoint and environment variables; see the full project documentation before configuring credentials. Do not commit access tokens or other secrets.

经授权的数据接入可使用项目文档中的数据入口和环境变量。配置凭证前请阅读完整项目文档；请勿将访问令牌或其他密钥提交到仓库。
