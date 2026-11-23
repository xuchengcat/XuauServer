# 服务器备份

由 root crontab 定时运行 `backup.sh`，每次创建完整 tar.gz 归档。时区为服务器 Asia/Shanghai。

## 分组与周期

| 组 | 来源 | 定时 | 存储目录 | 保留 |
|---|---|---|---|---|
| system | Ubuntu `/`、`/mnt/SDD128G` | 每周日 01:00 | `/mnt/HDD6T/commonbkp/system/` | 最近 3 份成功备份 |
| media | `/mnt/HDD14T/Pictures`、`/mnt/HDD14T/wechat` | 每月 1 日 01:00 | `/mnt/HDD6T/commonbkp/media/` | 最近 3 份成功备份 |
| all | 上述四项 | 仅手动 | `/mnt/HDD6T/commonbkp/all/` | 最近 3 份成功备份 |

备份集目录为 `backupset-<主机名>-<年月日>-<时分秒>/`。2026-11-23 之前的完整备份集保留在 commonbkp 根目录，不参与分组清理。

## 文件与配置

- `backup.sh`：备份、校验、发布与清理脚本。
- `backup.conf`：实际配置，含通知凭据，不应提交到 Git。
- `backup.conf.example`：配置模板。
- `exclude-root.txt`：系统归档排除规则。
- `RESTORE.md`：恢复说明，每组成功备份后也发布到该组目录。
- root crontab：配置周期，`sudo crontab -e` 修改；`crontab.example` 保存当前两条计划任务。
- `/var/log/backup-system.log`、`/var/log/backup-media.log`：两组独立日志，每次覆盖上次记录。
- `/var/log/backup.log`：旧调度的历史日志。

`SYSTEM_KEEP_GENERATIONS`、`MEDIA_KEEP_GENERATIONS` 可分别修改保留份数，未配置时使用 `KEEP_GENERATIONS`，默认 3。

## 手动检查及备份

```bash
sudo /mnt/SDD128G/server-backup/backup.sh --profile system --check
sudo /mnt/SDD128G/server-backup/backup.sh --profile media --check
sudo /mnt/SDD128G/server-backup/backup.sh --profile system
sudo /mnt/SDD128G/server-backup/backup.sh --profile media
```

无 `--profile` 参数等同 `--profile all`，仍备份四项，但写入 all 子目录。

## 完整性与保留策略

执行前检查目标挂载点、UUID、依赖和空间。system 不依赖 HDD14T 挂载；media/all 额外检查 HDD14T。空间要求为至少 100 GiB，或同组最新完整备份大小的 1.2 倍，取较大值。

所有组共用 `/run/lock/server-backup.lock` 互斥锁；同日触发时排队，避免并行争抢磁盘。每组独立创建 `.partial-*`，保留数字 UID/GID、权限、ACL 和扩展属性。归档通过 gzip 和 SHA-256 校验后，写入含组名的 `COMPLETE` 标记并原子发布，随后仅清理本组旧备份。

失败不会清理旧备份；超过 7 天的失败目录只会在本组下一次成功后清理。成功和失败均支持 Bark 通知。退出码 0 表示成功。

每份备份保存 system-metadata，包含分区、挂载、软件包和 Docker 清单。恢复时选择正确分组，先校验 SHA256SUMS，再解压需要的归档。

## 限制

这是文件级在线备份，未统一暂停容器或导出数据库。gzip/SHA-256 验证归档完整性，不能保证活跃数据库的事务一致性。仅目录变化造成的 tar 状态 1 会警告并继续；普通文件变化及其他错误仍失败。

影音、Nextcloud 外置数据、Frigate 录像以及 `/mnt/temp` 不在本方案范围内。根文件系统排除 `/mnt` 等路径，具体见 exclude-root.txt。
