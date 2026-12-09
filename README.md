# AeroAtlas

> Flight Atlas 数据镜像 + 航线查询 API。项目域名：**https://aeroatlas.cnrpg.top**（全链路 HTTPS：EO 回源 `443` HTTPS → 服务器 `443 ssl` → 本机 `4534`）。

AeroAtlas 把上游 [tjaffee99/flights#flight-atlas](https://github.com/tjaffee99/flights#flight-atlas) 每周发布的全球客运航线数据镜像到本机，并以 JSON API 输出，供机器人查询「两个机场之间」「两个国家之间」「某家航司」的航线。全部接口必须携带 `token=admin123456`，否则返回 **无权限**。

---

## 1. 链路与端口

```text
GitHub (tjaffee99/flights)
   │  数据：data/flights.json (约 2.5 MB) + data/others.json (约 0.35 MB)
   │
   ├── 更新检测：commits/main.atom?path=data/flights.json（提交标题 "Weekly data rebuild"）
   ├── 成功检测：Actions 页面 rebuild.yml（成功/失败/运行中）
   │
   └── Clash 代理 127.0.0.1:7897  ──►  raw.githubusercontent.com 下载
                                          │
                                          ▼
                            AeroAtlas 数据校验 + 原子替换
                                          │
                                          ▼
                          AeroAtlas API  0.0.0.0:4534（本机 HTTP）
                                          │
                           Windows Server nginx 443 ssl（HTTPS）→ 127.0.0.1:4534
                                          │
                           EO（EdgeOne）域名 aeroatlas.cnrpg.top --HTTPS 443--> 源站 443
                                          │
                                          ▼
                                 机器人 / 浏览器（全程 HTTPS 访问域名）
```

| 层 | 地址 | 说明 |
|---|---|---|
| API 本体 | `http://127.0.0.1:4534` | 仅本机 HTTP 监听，`config.json` 可改；不对公网开放 |
| Windows 反代 | `https://127.0.0.1:443` | nginx `443 ssl` / IIS ARR HTTPS 站点，转到 `4534`；443 是 EO 回源入口 |
| 内部兼容入口 | `http://127.0.0.1:4535` | 保留旧反代，仅内网 / 排障使用 |
| 公网域名 | `https://aeroatlas.cnrpg.top` | EO 反代，**回源协议 HTTPS、端口 443** |
| 出网代理 | `http://127.0.0.1:7897` | Clash 混合端口，仅用于访问 GitHub |

> **协议约定**：对外访问一律 `https://`；域名 → EO → 源站 nginx 全程 HTTPS。只有程序本机 `127.0.0.1:4534` 与 Clash 代理是 HTTP，不对外暴露。

---

## 2. 更新机制（关键）

上游工作流 `.github/workflows/rebuild.yml` 的计划任务是：

```yaml
cron: '17 6 * * 1'   # 每周一 06:17 UTC
```

只有 `checks.py` 通过且 `git diff` 非空时，才会提交一条标题为 `Weekly data rebuild` 的 commit。

AeroAtlas 的行为：

1. **每周一 07:00 UTC**（`schedule.pull_hour_utc`）触发一次检查。
2. 检查顺序：
   - `commits/main.atom?path=data/flights.json` 中出现本周（周一 06:17 UTC 之后）的 `Weekly data rebuild` 提交 → 视为更新完成；
   - 若 Actions 页面显示本周构建仍 `in_progress` → 未完成；
   - 若构建 `success` 但数据无变化（工作流不产生提交）→ 视为「本周已确认、无新数据」，不重复下载；
   - 若构建 `failure` → 不拉取，继续等待。
3. 未完成时**每 30 分钟复查一次**（`poll_interval_minutes`），直到确认完成再拉取。默认最多等待 24 小时（覆盖上游 340 分钟超时）；`max_wait_hours: 0` 表示无限等待。
4. 拉取时通过 Clash `7897` 下载原始 JSON，**自行计算 git blob SHA** 与本地比对：
   - SHA 相同 → 跳过写入，仅更新检查时间；
   - SHA 不同 → 校验字段/下标完整性 → 原子替换文件 → 自动重载内存索引。
5. 不使用 GitHub API，因此不受未认证 API 限流（本项目实测过 API 403 rate limit，已改为 Atom + Actions 页面 + raw 文件方案）。可选设置 `GITHUB_TOKEN` 也不需要——代码里没有调用 API。

状态记录在 `state/update_state.json`，日志在 `logs/aeroatlas.log`。

---

## 3. 环境与安装

- Python 3.10+（仅标准库，**无需 pip 安装依赖**）
- Clash 正在运行，混合端口 `7897` 可访问 GitHub
- Windows Server 上已有 nginx 或 IIS ARR，可配置 `443 ssl` HTTPS 反代（见 `deploy/`）

```bash
cd AeroAtlas
python main.py                      # 启动 API + 定时调度
python main.py --check-now          # 立即检查一次（不等待）
python main.py --pull-now           # 立即检查并等待拉取
python main.py --pull-now --force   # 强制重拉并覆盖本地
python main.py --no-scheduler       # 仅启动 API
python tests/test_smoke.py          # 离线冒烟测试（15 项）
```

配置在 `config.json`，支持环境变量覆盖：

| 环境变量 | 作用 |
|---|---|
| `AEROATLAS_TOKEN` | 访问令牌 |
| `AEROATLAS_PROXY` | 代理地址，如 `http://127.0.0.1:7897` |
| `AEROATLAS_PORT` | 监听端口 |
| `AEROATLAS_POLL_MINUTES` | 复查间隔（分钟） |
| `AEROATLAS_LOG_LEVEL` | 日志级别 |

如果 Clash 只提供 SOCKS5 而非混合端口，请把 `proxy_url` 写成 `http://127.0.0.1:7897`（Clash mixed-port 同时接受 HTTP CONNECT）；纯 `socks5://` 需要额外安装 PySocks，当前代码会给出明确提示。

---

## 4. 目录结构

```text
AeroAtlas/
├── README.md                 # 本文档
├── config.json               # 域名 / token / 端口 / 代理 / 调度配置
├── main.py                   # 入口：API + 调度器
├── aeroatlas/
│   ├── config.py             # 配置加载
│   ├── util.py               # 代理 HTTP、日志、SHA、原子写入
│   ├── updater.py            # 更新检测、校验、拉取、状态持久化
│   ├── dataset.py            # 列式数据索引与查询引擎
│   ├── scheduler.py          # 周一 07:00 UTC + 30 分钟轮询
│   └── api.py                # 4534 HTTP 服务与鉴权
├── data/
│   ├── flights.json          # 当前航线数据（初始已下载）
│   └── others.json           # 无定期航班的机场
├── state/
│   └── update_state.json     # 运行后生成：检查/拉取状态与历史
├── logs/
│   └── aeroatlas.log         # 运行后生成：滚动日志
├── deploy/
│   ├── nginx-443.conf        # Windows Server 443 HTTPS → 4534 反代（EO 回源）
│   ├── nginx-4535.conf       # 内部兼容入口 4535 → 4534
│   ├── iis-arr.md            # IIS ARR 备选方案
│   ├── edgeone.md            # EO 域名回源配置
│   └── nssm-service.md       # 注册为 Windows 服务
└── tests/
    └── test_smoke.py         # 离线冒烟测试
```

---

## 5. 鉴权（必读）

**所有接口都必须带 token**，支持两种方式：

```text
?token=admin123456        # 推荐，机器人最简单
X-Token: admin123456      # 请求头方式，可避免 token 出现在 URL 日志里
```

缺少或错误时返回 HTTP 403：

```json
{
  "code": 403,
  "error": "无权限",
  "message": "访问必须携带 token=admin123456，例如 /api/meta?token=admin123456"
}
```

> 安全提示：query string 会被 nginx / EO 访问日志记录。若在意 token 泄露，请用 `X-Token` 请求头，并在 nginx 配置里对 `/api/` 关闭 access_log（示例配置已处理）。

---

## 6. API 文档

Base URL：

- 公网（推荐，HTTPS）：`https://aeroatlas.cnrpg.top`
- 服务器本机（仅调试，HTTP）：`http://127.0.0.1:4534`

所有示例都要在 URL 末尾加 `token=admin123456`。

### 6.1 接口总览

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/` | 接口清单 |
| GET | `/api/health` | 服务与数据状态 |
| GET | `/api/meta` | 数据版本、来源、统计 |
| GET | `/api/routes` | **核心：航线查询** |
| GET | `/api/airports` | 机场搜索 |
| GET | `/api/airport/{IATA}` | 机场详情与热门航线 |
| GET | `/api/airlines` | 航司搜索 |
| GET | `/api/airline?name=` | 航司详情与航线网络 |
| GET | `/api/countries` | 国家列表 / 搜索 |
| GET | `/api/cities` | 多机场城市列表 / 搜索 |
| GET | `/api/admin/status` | 更新状态与实时检测结果 |
| GET | `/api/admin/logs?limit=100` | **最近调用日志**（token 已脱敏） |
| POST | `/api/admin/pull` | 手动触发检查/拉取（异步） |
| POST | `/api/admin/reload` | 从磁盘重载数据集 |

### 6.2 `/api/routes` 参数

| 参数 | 示例 | 说明 |
|---|---|---|
| `from` | `PEK` / `Beijing` / `CN` / `London` | 起点：IATA 代码、城市、国家或机场名 |
| `to` | `LAX` / `US` / `JFK` | 终点，识别规则同上 |
| `from_type` / `to_type` | `airport` / `city` / `country` | 强制指定端点类型，避免歧义 |
| `airline` | `Air China` | 航司名称（模糊匹配） |
| `airline_id` | `410` | 航司 ID（见 `/api/airlines`） |
| `country_from` / `country_to` | `CN` / `China` / `US` | 按国家过滤航线两端（可与 `from`/`to`/`airline` 叠加） |
| `min_pax` | `1000000` | 年旅客量下限 |
| `max_km` | `5000` | 距离上限（公里） |
| `sort` | `pax`（默认）、`distance`、`ab`、`ba`、`from`、`to`、`id` | 排序字段 |
| `order` | `desc`（默认）/ `asc` | 排序方向 |
| `limit` / `offset` | `50` / `0` | 分页，`limit` 最大 500 |
| `connections` | `1` | 追加一次中转方案（仅机场/城市端点） |
| `connections_limit` | `20` | 中转方案数量，最大 100 |

端点自动识别规则：2 位字母 → 国家；3 位字母 → IATA 机场；否则先匹配多机场城市，再匹配机场名/国家名，最后做子串搜索。用 `from_type` / `to_type` 可强制覆盖。

### 6.3 调用示例

**两个机场之间**

```bash
curl "https://aeroatlas.cnrpg.top/api/routes?from=PEK&to=LAX&token=admin123456"
```

**两个国家之间（双向，推荐）**

```bash
curl "https://aeroatlas.cnrpg.top/api/routes?from=CN&to=US&limit=20&token=admin123456"
```

> `from` / `to` 传国家码时返回两个国家之间**所有方向**的航线；`country_from` / `country_to` 是**单向**过滤（只返回起点国 → 终点国），适合按方向统计旅客量。

**某家航司的航线网络**

```bash
curl "https://aeroatlas.cnrpg.top/api/routes?airline=Air%20China&limit=50&token=admin123456"
```

**航司 + 国家组合过滤**

```bash
curl "https://aeroatlas.cnrpg.top/api/routes?airline=Delta%20Air%20Lines&country_from=US&country_to=CN&token=admin123456"
```

**无直飞时查一次中转**

```bash
curl "https://aeroatlas.cnrpg.top/api/routes?from=PEK&to=JFK&connections=1&connections_limit=5&token=admin123456"
```

**搜索机场 / 航司 / 城市**

```bash
curl "https://aeroatlas.cnrpg.top/api/airports?q=Beijing&token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/airlines?q=Delta&token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/cities?q=London&token=admin123456"
```

### 6.4 响应示例（节选）

```json
{
  "from": {"type": "airport", "key": "PEK", "label": "Beijing Capital International Airport", "airport_count": 1},
  "to":   {"type": "airport", "key": "LAX", "label": "Los Angeles International Airport", "airport_count": 1},
  "airline": null,
  "summary": {
    "total_routes": 1,
    "returned": 1,
    "offset": 0,
    "limit": 50,
    "total_passengers_per_year": 185420,
    "top_airlines": [
      {"id": 60, "name": "Air China", "route_count": 1},
      {"id": 904, "name": "United Airlines", "route_count": 1}
    ],
    "top_airports": [{"code": "LAX", "route_count": 1}, {"code": "PEK", "route_count": 1}]
  },
  "routes": [
    {
      "id": 6742,
      "from": {"code": "LAX", "name": "Los Angeles International Airport", "city": "Los Angeles",
               "country_code": "US", "country": "United States", "lat": 33.9425, "lon": -118.408},
      "to":   {"code": "PEK", "name": "Beijing Capital International Airport", "city": "Beijing–Capital",
               "country_code": "CN", "country": "China", "lat": 40.0773, "lon": 116.5967},
      "passengers_per_year": 185420,
      "passengers_ab": 92960,
      "passengers_ba": 92460,
      "distance_km": 10037,
      "flight_time_minutes": {"ab": 860, "ba": 725},
      "airlines": [{"id": 60, "name": "Air China"}, {"id": 904, "name": "United Airlines"}],
      "sources": ["US DOT"],
      "frequency": {"per_week": 7.0, "months": 12, "seats_per_flight": 303,
                    "load_factor": 0.84, "source_id": 1},
      "seasonal": false,
      "months": 0,
      "year": 0
    }
  ],
  "warnings": []
}
```

字段含义：

- `from` / `to`：航线在上游数据中的原始方向；用 `from=PEK&to=LAX` 查询时，返回结果的 `from`/`to` 可能是 `LAX`→`PEK`（查询按「两端」匹配，不区分方向）。
- `passengers_ab` / `passengers_ba`：两个方向各自的年旅客量；`passengers_per_year` 为两者之和。
- `flight_time_minutes.ab` / `.ba`：两个方向的平均飞行时间（分钟）；`0` 表示上游没有该方向数据。
- `sources`：上游数据来源简称（如 `US DOT`、`Estimate`）。
- `frequency`：有官方班次数数据时为 `{per_week, months, seats_per_flight, load_factor, source_id}`，否则 `null`。
- `distance_km`：按机场经纬度计算的大圆距离，不等同于绕飞空域后的实际航程。
- `connections`：仅在 `connections=1` 时出现，元素含 `from / via / to / distance_km / passengers_per_year / legs`。

### 6.5 机器人调用（Python）

```python
import requests

BASE = "https://aeroatlas.cnrpg.top"
TOKEN = "admin123456"

def routes(**params):
    resp = requests.get(f"{BASE}/api/routes", params={**params, "token": TOKEN}, timeout=30)
    resp.raise_for_status()
    return resp.json()

# 机场之间
print(routes(**{"from": "PEK", "to": "LAX"})["summary"]["total_routes"])

# 国家之间
print(routes(country_from="CN", country_to="US", limit=20)["summary"]["total_routes"])

# 航司网络
print(routes(airline="Air China", limit=10)["summary"]["total_routes"])
```

### 6.6 调用日志（会显示每一次请求）

每次 API 调用（成功、鉴权失败、404、500 都会记录）会：

1. 实时打印到控制台（形如 `INFO 2026-12-09T... GET 127.0.0.1 /api/routes?from=PEK&to=LAX -> 200 (12.34 ms)`）；
2. 写入 `logs/access.log`（滚动，5 MB × 5，与 `logs/aeroatlas.log` 分开）；
3. 保存在内存环形缓冲区（最近 1000 条），可通过接口查看：

```bash
curl "https://aeroatlas.cnrpg.top/api/admin/logs?limit=100&token=admin123456"
```

返回示例：

```json
{
  "buffered": 6,
  "returned": 6,
  "logs": [
    {
      "time": "2026-12-09T13:30:12Z",
      "method": "GET",
      "path": "/api/routes?from=PEK&to=LAX",
      "client": "203.0.113.10",
      "status": 200,
      "duration_ms": 12.34,
      "auth": "ok",
      "user_agent": "python-requests/2.32"
    },
    {
      "time": "2026-12-09T13:30:10Z",
      "method": "GET",
      "path": "/api/meta",
      "client": "203.0.113.10",
      "status": 403,
      "duration_ms": 0.42,
      "auth": "denied",
      "user_agent": "curl/8.0"
    }
  ]
}
```

字段说明：`path` 中的 `token` 参数**已脱敏**，`X-Token` 请求头不会写入日志；`client` 优先取 `X-Forwarded-For`（经 EO / nginx 反代时的真实来源 IP）；`auth` 为 `ok` 或 `denied`；`duration_ms` 为处理耗时。

> 注意：nginx 配置里关闭了 access_log 以避免 token 落到反代日志；调用日志由 AeroAtlas 自身记录并脱敏，所以仍然可查。

---

## 7. 部署到 Windows Server

### 7.1 注册为服务

见 [`deploy/nssm-service.md`](deploy/nssm-service.md)。用 NSSM 把 `python main.py` 注册为服务，设置工作目录为项目根目录，失败自动重启。也可以用任务计划程序，但服务方式更适合长期运行。

### 7.2 443（HTTPS）→ 4534 反代

- nginx：直接用 [`deploy/nginx-443.conf`](deploy/nginx-443.conf)（`443 ssl`，需替换证书路径），`proxy_pass http://127.0.0.1:4534`；[`deploy/nginx-4535.conf`](deploy/nginx-4535.conf) 保留作内网兼容入口。
- IIS：按 [`deploy/iis-arr.md`](deploy/iis-arr.md) 安装 ARR + URL Rewrite，站点绑定 **HTTPS 443** 并选域名证书，规则转发到 `http://127.0.0.1:4534`，**勾选保留查询字符串**（token 在 query 里）。
- 防火墙放行 EO 回源段的 `443/tcp`。

### 7.3 EO 域名

见 [`deploy/edgeone.md`](deploy/edgeone.md)。要点：

- 域名：`aeroatlas.cnrpg.top`
- 回源：服务器公网 IP，**端口 443，协议 HTTPS**（证书需覆盖该域名；无证书时可临时回源 4535/HTTP，但不属推荐链路）
- API 路径关闭缓存（或缓存 0 秒），EO 侧开启 HTTPS 并强制 HTTPS 跳转
- 4535 仅作内部兼容入口，不参与公网回源

访问方式：

```text
https://aeroatlas.cnrpg.top/api/routes?from=PEK&to=LAX&token=admin123456
```

---

## 8. 运维与排错

| 场景 | 处理 |
|---|---|
| 服务启动后接口 403 | 检查是否带 `token=admin123456`；反代是否把 query string 透传 |
| 403 来自 EO 而不是程序 | EO 的 WAF / 缓存规则可能拦了 query，检查域名规则 |
| `--check-now` 卡住或超时 | 确认 Clash 7897 已启动；`python main.py --check-now` 会打印抓取错误 |
| 一直显示 `waiting_for_upstream` | 上游本周构建未完成或未发布 commit；用 `/api/admin/status` 查看 `live_check` 与 `last_run` |
| 本地数据与上游不一致 | `python main.py --pull-now --force` 强制重拉；会先校验再原子替换 |
| 端口被占用 | `netstat -ano -p TCP` 找 PID，`taskkill /PID <pid> /F` |
| 更新后 API 仍是旧数据 | `POST /api/admin/reload?token=admin123456`；正常拉取会自动重载 |
| 运行日志 | `logs/aeroatlas.log`（滚动，5 MB × 5） |
| 调用日志 | 控制台实时显示；`logs/access.log`；接口 `/api/admin/logs?limit=100&token=admin123456` |
| 状态 | `state/update_state.json`，含最近 30 次检查/拉取历史 |

手动触发拉取是异步的：

```bash
curl -X POST "https://aeroatlas.cnrpg.top/api/admin/pull?token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/admin/status?token=admin123456"
```

---

## 9. SHA-256 校验

当前随仓库附带的数据文件校验值（初始快照；每周自动拉取后以 `state/update_state.json` 和实际文件为准）：

| 文件 | 字节数 | SHA-256 | git blob SHA |
|---|---:|---|---|
| `data/flights.json` | 2,526,557 | `c1a98bbd8ea096d78d9bd75e598c27680693528ebac056347e991d3438d49476` | `840a0ad537b76725711adde207c26b604c1bdf66` |
| `data/others.json` | 347,139 | `b358051726a3b0c74fe2a44ef83cc288ea481665055b1b17ed08ce66f3cbefa6` | `56a512a8a4b2521e2517debb6ccad15dbffc2cbe` |

- `/api/meta` 返回的 `data_sha256` 即 `flights.json` 的 SHA-256。
- `state/update_state.json` 中的 `last_sha256` / `last_blob_sha` 与本地实际文件一致。
- 本地复核命令（PowerShell）：

```powershell
Get-FileHash data\flights.json -Algorithm SHA256
Get-FileHash data\others.json  -Algorithm SHA256
```

---

## 10. 数据来源与许可

数据来自 [tjaffee99/flights](https://github.com/tjaffee99/flights#flight-atlas)，由上游每周从 Wikipedia 机场条目、OurAirports、Wikidata 以及各国官方统计重建。原始许可见上游 README：Wikipedia CC BY-SA 4.0、OurAirports 公共领域、Wikidata CC0、印度 DGCA 数据 ODbL 1.0 等。本项目仅做镜像与 API 封装，请在使用时遵守上游署名要求。

数据特点：这是「当前在飞航线」的年度旅客量估算集合（约 3.3 万条航线），不是实时航班时刻或票务接口；部分数值由模型估算（上游当前约 38% 为估算）。

---

## 11. 版本

- `1.0.0`：初始版本；UTC 周一 07:00 调度、30 分钟轮询、Clash 代理拉取、完整性校验、航线/机场/航司/国家 API、token 鉴权、反代与 EO 部署文档。
- `1.0.1`：新增调用日志（控制台 + `logs/access.log` + `/api/admin/logs`），日志中 token 脱敏；README 补充 SHA-256 校验章节。
- `1.0.2`：README 统一为全链路 HTTPS 协议说明（域名 → EO → 源站 443 → 本机 4534）。
- 仓库对象格式：Git **SHA-256**（`git init --object-format=sha256`），与 `https://github.com/jintao3652-cell/AeroAtlas` 远端保持一致；克隆后请勿用 SHA-1 仓库直接推送。
