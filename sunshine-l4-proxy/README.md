# xugame 四层串流代理

部署日期：2026-12-07。仅修改本目录并新建独立容器 sunshine-l4-proxy。

## 入口与后端

- 内网入口：192.168.2.1
- 当前外网 IPv6：2408:823c:5006:3636:26cf:24dd:7a1a:d5eb（PPPoE 重连后前缀可能改变）
- 后端：192.168.2.2，同端口转发。
- TCP：47984、47989、48010；UDP：47998、47999、48000。
- IPv4 / IPv6 同时监听，后端统一 IPv4；不终止 Sunshine TLS，不添加 PROXY 头。
- 未开放管理端口 47990；现有 NPM 网站与 xugame 配置均未修改。
- 当前服务器 INPUT 防火墙为 ACCEPT，因此未添加多余防火墙规则。
- 镜像复用本机已有 OpenResty 镜像，以 immutable image ID 固定，绕过 NPM 的应用入口独立启动 nginx。升级或清理镜像前应保留该镜像。
- restart=unless-stopped；Docker 随主机启动时自动恢复。只读容器、非 root、移除 capabilities；日志轮转 10MB × 3。

## DNS 与外网限制

沿用既有约定：公网 DNS/DDNS、hosts 由用户管理，本次没有修改。

拟用名称 xugame.speedtest.xuccat.dpdns.org；当前公网解析 NXDOMAIN。
需要添加 DNS-only AAAA，指向上述服务器公网 IPv6，并让既有 DDNS 跟随 PPPoE 地址更新。
不要启用普通 HTTP CDN 代理，不使用网站的 :444 端口。
服务器 IPv4 为 100.127.47.236（CGNAT）；纯 IPv4 外网客户端目前不能直连。
域名带 speedtest 不能保证避免运营商限速。

## 验证边界与验收

配置语法检查通过；双栈 6 个端口监听均存在。
selftest.py 在独立临时容器和回环地址上，用生产配置副本验证 12 项 TCP/UDP IPv4/IPv6 到 IPv4 的双向转发；UDP 验证多个请求、每请求多个响应。测试容器与临时后端自动清理。
这不是对真实 Sunshine 或公网线路的测试。生产配置在自测期间没有改变。
部署时 xugame 的 ARP 为 FAILED，SSH 与三个 Sunshine TCP 端口均超时；实际监听端口尚不能远程复核，采用此前已知默认端口。

用户验收：
1. 打开 xugame 并确保 Sunshine 运行，先确认 Moonlight 直连 192.168.2.2 可用。
2. Moonlight 手动添加服务器 192.168.2.1，确认代理内网串流。
3. 使用有 IPv6 的外网，手动添加上述服务器 IPv6；或配置 AAAA 后添加域名。输入主机地址，不要加 https:// 或 :444。
4. 如需要配对，在 xugame 的 Sunshine 管理界面完成 PIN 配对；管理界面没有通过本代理暴露。
5. 验证视频、声音、手柄、重连，持续运行 10 分钟；码率应低于实际可用上行。

## 运维与回滚

```bash
cd /mnt/SDD128G/sunshine-l4-proxy
docker compose ps
docker compose logs --tail 100
docker exec sunshine-l4-proxy nginx -e /dev/stderr -t -c /etc/sunshine-proxy/nginx.conf
python3 selftest.py
# 回滚：停止并移除本次独立容器；不影响 xugame、NPM 与防火墙。
docker compose down
```

配置修改后先 nginx -t，再使用 docker compose restart。nginx.conf 挂载为单文件，原子替换文件后需要重建容器以刷新挂载。

## 2026-12-20 视频 UDP 异常修复

抓到视频发送端 `shared connection is busy`，已为串流 UDP 显式设置 4 MiB socket 缓冲，并提高仅用于显式申请的内核上限至 8 MiB。默认缓冲未改；12 项隔离双栈 echo 和控制接口检查通过，真实客户端串流仍需复测。完整证据、参数备份、限速验收步骤和回退见 `/mnt/SDD128G/codex/network/records/sunshine-fix-20261220/README.md`。
