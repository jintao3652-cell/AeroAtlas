# IIS ARR 反代方案（443 HTTPS → 4534）

如果 Windows Server 上不用 nginx，可用 IIS + Application Request Routing (ARR)。

## 1. 安装

1. 安装 IIS（角色：Web 服务器）。
2. 安装 [URL Rewrite](https://www.iis.net/downloads/microsoft/url-rewrite)。
3. 安装 [Application Request Routing](https://www.iis.net/downloads/microsoft/application-request-routing)。

## 2. 启用代理

1. 打开 IIS 管理器 → 服务器节点 → **Application Request Routing Cache**。
2. 右侧 **Server Proxy Settings** → 勾选 **Enable proxy** → 应用。

## 3. 新建站点

- 站点名称：`AeroAtlas-Proxy`
- 物理路径：任意空目录（例如 `C:\inetpub\aeroatlas`）
- 绑定：`https`，端口 `443`，主机名 `aeroatlas.cnrpg.top`，并选中覆盖该域名的 SSL 证书（若本机测试可留空）

## 4. URL Rewrite 入站规则

在该站点 → **URL Rewrite** → **Add Rule(s)** → **Reverse Proxy**：

- Incoming URL pattern：`(.*)`
- Rewrite URL：`http://127.0.0.1:4534/{R:1}`
- 勾选 **Append query string**（关键：`token=admin123456` 在 query 中，必须透传）
- 勾选 **Use URL Rewrite to inspect incoming requests**
- 完成后确认生成的 `web.config` 中有：

```xml
<rewrite>
  <rules>
    <rule name="AeroAtlas Reverse Proxy" stopProcessing="true">
      <match url="(.*)" />
      <action type="Rewrite" url="http://127.0.0.1:4534/{R:1}" appendQueryString="true" />
    </rule>
  </rules>
</rewrite>
```

## 5. 注意事项

- 关闭 IIS 输出缓存（Output Caching），否则 API 响应可能被缓存导致数据看起来没更新。
- IIS 默认日志会记录 query string，包含 token。若需避免泄露，在站点「日志」设置里自定义字段，去掉 `cs-query-string`。
- 若要把管理接口 `/api/admin/pull`、`/api/admin/reload` 限制在内网，可在 URL Rewrite 里加一条更早的规则，对 `^api/admin/(pull|reload)$` 返回 403。
- 改完配置后 `iisreset` 或重启站点。

## 6. 验证

```bash
curl "https://aeroatlas.cnrpg.top/api/meta?token=admin123456"
curl "https://aeroatlas.cnrpg.top/api/routes?from=PEK&to=LAX&token=admin123456"
```

两条都应返回 200；去掉 token 应返回 403「无权限」。
