# Recurring actions

每天北京时间08:00开始检查，完成后主动向当前飞书私聊发送一份日报。2026-12-01首份日报已发送，初始GitHub和存储基线已建立；下次2026-12-02 08:00。运行不调用Codex，不消耗AI token。现有备份、下载、服务运行计划均不改动。

## 当前任务

| 检查 | 范围 | 汇报 |
|---|---|---|
| GitHub | xuchengcat名下所有公开仓库（当前4个，含fork） | 当前Star/Fork计数及相对上次净增减；未关闭Issue/PR；新增、关闭、重新打开和有更新的Issue/PR |
| Storage | Linux根目录`/`所在SSD、/mnt/HDD14T、/mnt/HDD6T | SSD整体已用/总量/可用；根目录主要占用及其中SDD128G明细；HDD目录占用及增长 |
| 智己奖励话题 | 当前灵感话题、公开详情、官方活动正文和规则图 | 新增/规则变化、有效期、奖励及条件；排除提车类与已完成且不可重复的机会 |
| MoviePilot | 昨天北京时间00:00至今天00:00 | 新增任务、成功/失败整理记录、Transmission保留任务中的实际完成时间与文件数量 |

日报每天推送，无变化也有简报。存储报警默认Linux根目录所在SSD已用空间增加≥5 GiB、任一HDD增加≥50 GiB；一级子目录达到对应阈值也提示，列出前三个增长来源。这是相对上次成功检查的净增量，不是历史所有写入总量。

## 目录

- `config.json`：运行配置，含当前聊天ID，忽略Git；`config.example.json`为无聊天ID模板。
- `jobs/daily-check/checks.py`：只读数据采集。
- `jobs/daily-check/run.py`：锁、日报、状态及推送编排。
- `jobs/daily-check/notify.mjs`：复用当前bridge profile，通过现有飞书应用发送消息。
- `systemd/`：已安装至`/etc/systemd/system/`的服务与定时器源文件。
- `state/baseline.json`：最后确认推送成功后的GitHub/存储基线。
- `state/runs/YYYY-MM-DD.json`：采集结果、待提交基线和发送状态；同目录receipt.json为飞书回执。
- `state/bridge.env`：当前bridge上下文路径和profile名，不存应用密钥；0600。
- `logs/YYYY-MM-DD.txt`：发出的日报正文；`logs/preview.json`为最近只读预览。
- `tests/`：日期边界、阈值、GitHub变更/失败保留基线、下载完成识别的测试。

## 调度与可靠性

使用系统级`recurring-actions-daily.timer`，`OnCalendar=*-*-* 08:00:00 Asia/Shanghai`，`Persistent=true`。关机错过时在再次启用后补跑当前日期检查；不会回放全部漏过日期。服务以xuau运行，读取受限目录时仅用sudo执行低IO优先级du；不依赖当前agent子进程存活，bridge会话结束不会终止系统定时器。

systemd同一服务不重叠，程序还持有flock。按日期去重：已有发送回执或sent状态时不重复发送。飞书消息使用固定UUID；发送失败最多自动启动3次、间隔120秒，重用已生成的日报。超过50分钟仍无确认回执时停止盲重发，需人工检查当前聊天和本地待发送结果。

服务总超时15分钟；各磁盘du超时240秒；GitHub有分页上限、网络超时和有限重试。单项失败会在日报里提示，保留该项上次成功基线。HDD挂载缺失时不会把空挂载目录记录为磁盘容量。

## 数据来源和边界

- GitHub使用官方REST API，分页获取所有公开仓库及Issue；PR单独识别，不混入Issue数。Star/Fork为快照净变化，不能还原一天内相互抵消的加星/取消。现有GitHub凭据通过服务器git credential helper临时读入内存，未复制保存、未写入日志；失效或接口限流会明确报告。
- SSD监控以`/`所在文件系统的实际已用空间为主（与df的Used口径一致），根目录明细用`du -x -B1 --max-depth=2 /`。`/mnt/SDD128G`只在根目录明细中展示，已计入`/mnt`，不重复累加、不单独作为SSD容量。HDD仍使用`du -x -B1 --max-depth=1`。目录扫描不跨文件系统，不读文件内容，统计实际分配块，硬链接按du语义去重；挂载在/mnt下的HDD内容不计入SSD。文件系统Used与du合计可能因元数据、已删除但仍打开的文件而不同。目录扫描会耗时，所以08:00为启动时间、推送在检查完成后。
- MoviePilot SQLite通过`mode=ro`和`query_only`查询，尊重WAL，不编辑数据库。新增任务与成功整理记录分开，不把开始下载等同于完成。
- Transmission仅调用`torrent-get`，通过hash与MoviePilot历史匹配，排除手工添加的无关任务；认证从MoviePilot已有下载器配置临时读取，未复制或输出。下载器中已删除的任务无法凭RPC恢复完成时间，以MoviePilot整理记录作为另一证据；成功整理数量按记录数，不保证等于独立文件总数。
- 飞书复用当前LARK_CHANNEL及当前profile，不绕回普通配置、不自行bind。日志/状态为私有文件，Git忽略。推送的是同一私聊的应用消息，不是自动唤醒当前Codex会话，也不会触发AI分析。

## 维护

查看下次运行：`systemctl list-timers recurring-actions-daily.timer`

查看最近日志：`journalctl -u recurring-actions-daily.service -n 30`

只检查、不推送、不推进基线：
`python3 /mnt/SDD128G/recurring-actions/jobs/daily-check/run.py --check-only`

手动补跑：`sudo systemctl start recurring-actions-daily.service`（本日已发则跳过）。

暂停：`sudo systemctl disable --now recurring-actions-daily.timer`。

修改阈值/范围：编辑config.json；更改时间则修改systemd源timer，安装至/etc/systemd/system后daemon-reload并restart timer。

超过安全重试窗口但未确认的发送，不要直接删除状态重发；先按日报末尾的`daily-check:日期`标记核对私聊。日志和历史状态目前保留，不自动删除。检查脚本不自动修复、重启容器、删除文件、提交Git或新增下载任务。

参考：[GitHub Issue REST API](https://docs.github.com/en/rest/issues/issues)、[systemd timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)。

2026-12-01修正：按用户要求将SSD范围由/mnt/SDD128G目录改为Linux根文件系统/。已单独更新存储基线并保留原基线备份，不改写当天已发出的历史日报；从下次日报使用新口径。

2026-12-01展示精简：存储摘要仅列Linux根目录下占用最大的前三个一级目录，不额外展开SDD128G子目录；其数据仍包含在/mnt和SSD整体中。增长报警及两个HDD摘要继续保留。


2026-12-02新增智己奖励话题：沿用每天08:00的同一任务和飞书私聊，次日生效，不重复发送今天已发的日报。通过智己社区技能复用HA加密会话只读查询，不报名、不投稿、不登记作品链接。新增与规则变更按话题ID和官方规则内容指纹对比；话题奖励开关/时间字段不作为整个活动无奖励或结束的依据。有效期以正文说明及人工核验为准。提车、首周提车体验、锁单类排除。

`jobs/daily-check/im_rewards.py`负责新检查；`state/im-rewards-known.json`保留人工核验的奖励与个人平台参与状态，官方正文指纹变化后旧奖励金额自动失效。冬日社区帖已标完成，仅保留待核实的站外机会；站外登记未知不代表未参加。更新参与状态时填写`completed_platforms`，不因未领奖再次推荐已完成的平台。

官方规则图使用本机免费Tesseract（chi_sim+eng）读取，完整结果缓存至`state/im-rewards-cache/`；新增活动的OCR仅作线索，未人工核验的金额和资格明确标注待核实，不自动承诺奖励。查询失败保留旧基线并报告错误。灵感分页不完整时显式告知；当前不声称覆盖达人独立任务全量列表。现有5项人工核验活动作为初始基线，不把今天已告知的话题重复标为新增。

单独预览（不发送、不推进基线）：在Python中调用`im_rewards_check(config, baseline.get('im_rewards'), now)`；最近验证结果在`logs/im-rewards-preview.json`。调度仍由现有systemd timer管理，无需当前聊天或agent常驻；不调用AI模型。
