# 用 NSSM 注册为 Windows 服务

目标：让 `python main.py` 开机自启、崩溃自动重启，日志写入项目目录。

## 1. 准备

1. 下载 [NSSM](https://nssm.cc/download)，解压到例如 `C:\Tools\nssm\`。
2. 确认项目路径，例如：`D:\HugoMoveData\User\16832\Videos\新建文件夹\AeroAtlas`。
3. 确认 `python` 可用（命令行执行 `python --version`）。

## 2. 安装服务（管理员 CMD）

```bat
"C:\Tools\nssm\win64\nssm.exe" install AeroAtlas "C:\Users\16832\AppData\Local\Programs\Python\Python313\python.exe" "D:\HugoMoveData\User\16832\Videos\新建文件夹\AeroAtlas\main.py"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas AppDirectory "D:\HugoMoveData\User\16832\Videos\新建文件夹\AeroAtlas"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas DisplayName "AeroAtlas Flight API"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas Description "Flight Atlas mirror and route API on port 4534"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas stdout "D:\HugoMoveData\User\16832\Videos\新建文件夹\AeroAtlas\logs\service-stdout.log"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas stderr "D:\HugoMoveData\User\16832\Videos\新建文件夹\AeroAtlas\logs\service-stderr.log"
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas AppExit Default Restart
"C:\Tools\nssm\win64\nssm.exe" set AeroAtlas Start SERVICE_AUTO_START
"C:\Tools\nssm\win64\nssm.exe" start AeroAtlas
```

> 若 Python 路径不同，用 `where python` 查实际路径后替换。路径含中文没问题，但整段路径必须用引号包住。

## 3. 常用管理

```bat
"C:\Tools\nssm\win64\nssm.exe" status AeroAtlas
"C:\Tools\nssm\win64\nssm.exe" stop AeroAtlas
"C:\Tools\nssm\win64\nssm.exe" restart AeroAtlas
"C:\Tools\nssm\win64\nssm.exe" remove AeroAtlas
```

也可在 `services.msc` 中找到 **AeroAtlas Flight API** 启停。

## 4. 验证

```bat
curl "http://127.0.0.1:4534/api/health?token=admin123456"
curl "http://127.0.0.1:4535/api/health?token=admin123456"
netstat -ano -p TCP | findstr :4534
```

两个端口都应通；`netstat` 显示 Python 进程监听 `0.0.0.0:4534`。

## 5. 任务计划程序备选

若不想装 NSSM：

- 新建任务，触发器「计算机启动时」；
- 操作：启动程序 `python.exe`，参数 `main.py`，起始目录填项目根目录；
- 勾选「不管用户是否登录都要运行」；
- 在「设置」中勾选「如果任务失败，重新启动，每隔 1 分钟，最多 3 次」。

注意：任务计划程序启动的进程同样需要能访问 Clash `127.0.0.1:7897`；若 Clash 是普通用户进程且服务以 SYSTEM 运行，代理端口通常仍可连（监听 127.0.0.1），但请实测确认。
