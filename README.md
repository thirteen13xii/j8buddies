# j8buddies：uv + 现有数据部署包

此包包含代码、pyproject.toml、uv.lock，以及打包时的当前数据库和上传文件。它不是空白安装包；请保留 data，不要重新初始化或用示例数据覆盖。

## 1. 准备与安装

以下以 Debian/Ubuntu VPS、项目目录 /opt/j8buddies 为例。服务器需要 uv 和系统 Python 3.11+。

uv 官方安装说明：https://docs.astral.sh/uv/getting-started/installation/

解压后执行：

```bash
cd /opt/j8buddies
python3 --version
uv --version
uv sync --locked --no-dev --python /usr/bin/python3
```

确认 /usr/bin/python3 版本至少为 3.11，否则先安装满足要求的 Python，并将 --python 参数改为其路径。使用 VPS 的系统 Python 可避免服务账号无权访问 root 私有目录内的托管解释器。

不复制 Windows 的 .venv；uv 将根据锁文件在 VPS 创建 Linux 环境。

## 2. 试运行

```bash
cd /opt/j8buddies
J8BUDDIES_DATA_DIR=/opt/j8buddies/data uv run --frozen --no-sync python -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8080 --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1
```

检查 http://127.0.0.1:8080/j8buddies/ 。现有账号仍使用原密码，现有资源、评分和预览会读取包内 data。

uv sync --locked 用锁文件安装；服务启动使用 --frozen --no-sync，避免每次重启同步/修改依赖。不要对现有 data 运行清空或导入示例操作。

## 3. 设置开机启动

先确认 uv 的实际绝对路径：

```bash
command -v uv
```

deploy/j8buddies-uv.service 默认使用 /usr/local/bin/uv，需按实际路径修改 ExecStart；该路径和解释器必须能由 www-data 访问，不应放在 /root 私有目录。其他发行版可将 www-data 改为专用服务账号。

```bash
cd /opt/j8buddies
sudo mkdir -p data .uv-cache
sudo chown -R www-data:www-data data .uv-cache
sudo cp deploy/j8buddies-uv.service /etc/systemd/system/j8buddies.service
sudo systemctl daemon-reload
sudo systemctl enable --now j8buddies
sudo systemctl status j8buddies
```

查日志：journalctl -u j8buddies -f。安装依赖后再启服务，服务运行时不联网安装依赖。

## 4. 公网与 HTTPS

参考 deploy/nginx.conf.example 配置 Nginx，example.com 换为实际域名，并申请证书、启用 HTTPS。访问链接为 https://你的域名/j8buddies/。

- 只向公网开放反向代理需要的 80/443，后端绑定 127.0.0.1:8080。
- 保留 Host 和 X-Forwarded-Proto 转发，保证密码登录、站内修改校验和 Secure Cookie 正常。
- 保留 proxy_buffering off、长连接超时及上传设置，支持实时更新和媒体文件。
- 保持单 worker；当前实时通知在单进程管理。
- 上传容量受 VPS 磁盘与带宽限制。示例 Nginx 不限制请求大小，管理员可按实际容量设置。
- 不要将项目目录、数据库或整个 data 目录作为公开静态目录。

## 5. 数据与切换

- data/j8buddies.sqlite3：现有账号密码哈希、资源、评分、预览记录等。
- data/uploads/：数据库对应的图片、音频和视频文件。
- RELEASE-MANIFEST.json：快照时间、记录数量和文件哈希，供对方核对。
- 包内不带历史备份、Windows 虚拟环境、运行日志和进程号。

打包时曾短暂停止原网站，以保证数据一致，随后恢复了原网站。快照之后在原网站新增的内容不在此包里。正式迁移时请选定最终切换时间，避免新旧两边同时录入产生分叉。

此包包含账号数据库和上传内容，仅交给可信的部署者，不要放到公开代码仓库或公开下载站。

## 6. 验收

从外部网络打开公网 HTTPS 地址，检查原账号登录、现有资源与预览、评分评价、视频播放、单份预览添加/删除、两浏览器同步。重启服务后再检查一次持久化。

当前采用共享管理权限，所有登录扎啤均可管理资源和预览。
