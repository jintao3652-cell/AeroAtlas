# EO（EdgeOne）域名反代配置

域名：**`aeroatlas.cnrpg.top`**

链路：

```text
访客/机器人 --HTTPS--> EdgeOne --HTTPS 443--> 服务器公网IP:443 (nginx ssl) --本机--> 127.0.0.1:4534
```

## 1. 添加站点与域名

1. 进入腾讯云 EdgeOne 控制台 → 站点 → 添加站点，填入 `aeroatlas.cnrpg.top`。
2. 按控制台提示完成 DNS 接入（CNAME 到 EO 分配的地址）。
3. 待域名状态变为「正常」。

## 2. 配置源站

新增「源站」或「负载均衡」：

| 项 | 值 |
|---|---|
| 源站类型 | IP 地址 / 域名 |
| 源站地址 | Windows Server 的公网 IP |
| 端口 | `443` |
| 协议 | `HTTPS` |
| 权重 | 100 |

安全组/防火墙需放行来自 EO 回源 IP 段的 `443/tcp`（至少允许 EO 官方回源段）。

## 3. 域名规则

在 `aeroatlas.cnrpg.top` 的规则引擎 / 站点加速规则中：

- **回源 Host**：填 `aeroatlas.cnrpg.top`（或服务器 IP，二者均可，AeroAtlas 不校验 Host）。
- **缓存**：对 `/api/*` 设置为**不缓存**（缓存 TTL 0），或仅缓存静态内容。`update_state` 与数据版本会变化，缓存会导致返回旧数据。
- **HTTPS**：开启，Certificate 选择该域名的证书；强制 HTTPS 跳转。
- **智能加速 / WebSocket**：保持默认即可，API 是普通 HTTP JSON。
- **WAF / Bot 管理**：如果开启后机器人请求被拦，请放行带 `X-Token` 或 query `token=admin123456` 的请求；不要把 token 规则放到 WAF 日志里明文记录。

## 4. 源站 HTTPS 准备

1. 为 `aeroatlas.cnrpg.top` 准备证书（fullchain + privkey），放到服务器固定目录。
2. 在 Windows Server 的 nginx 上启用 [`nginx-443.conf`](nginx-443.conf)：`listen 443 ssl http2`，配置 `ssl_certificate` / `ssl_certificate_key`，`proxy_pass http://127.0.0.1:4534`。
3. 该配置同时监听 80 并 301 跳转到 HTTPS；`X-Forwarded-Proto` 固定为 `https`。
4. `4535` 仅作内网 / 排障兼容入口，不参与公网回源。

## 5. 验证

```bash
# 基础鉴权
curl -i "https://aeroatlas.cnrpg.top/api/meta?token=admin123456"

# 无 token 应返回 403 无权限
curl -i "https://aeroatlas.cnrpg.top/api/meta"

# 核心查询
curl "https://aeroatlas.cnrpg.top/api/routes?from=PEK&to=LAX&token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/routes?country_from=CN&country_to=US&token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/routes?airline=Air%20China&token=admin123456"
```

返回 200 且 JSON 中 `summary.total_routes > 0` 即表示全链路通。

## 6. 获取方式总结

- 公网：`https://aeroatlas.cnrpg.top/api/...?token=admin123456`
- 服务器本机：`http://127.0.0.1:4534/api/...?token=admin123456`（仅调试，HTTP）
- 本机：`http://127.0.0.1:4534/api/...?token=admin123456`
