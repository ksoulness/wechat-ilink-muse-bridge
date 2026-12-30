# 生产嫁接层（production graft）

上游 `ilink.py` + hook/daemon 解决「能收发」；这一层解决「长期跑
不烧配额、不被保活消息吵醒、旧 cron 不用改」。背景与拓扑见
[`docs/production-fusion.md`](../../docs/production-fusion.md)。

| 文件 | 作用 |
| --- | --- |
| `keepalive_prefilter.py` | hook 唤醒前扫 pending 队列：精确「保活」静默移除；任一主人入站重置 24h 窗口与连续出站计数，并补推排队汇总 |
| `wx_send.py` + `wx-send-shim.sh` | 统一出站层：连续第 7/8/9 条末尾提醒回复标剩余 3/2/1 次，满 9 条排队合并只留最新汇总（exit 4）绝不发第 10 条，失败落日志、绝不盲重试 |
| `wechat_window_check.py` | watchdog 每分钟跑：距上次入站 23–24h 每窗口提醒一次，满 9 条 exit 5 改唤醒主聊天 |

完整规则见 [`docs/wechat-rules.md`](../../docs/wechat-rules.md)。

## 接线

```bash
# 1. hook 命令链：wake 之前先预过滤（ILINK_DATA_DIR 与桥一致）
ILINK_DATA_DIR=<data-dir> python3 keepalive_prefilter.py <state-dir>/ilink-pending.json

# 2. watchdog hook 每分钟检查 24h 窗口到期提醒（exit 5 时唤醒主聊天）
ILINK_HOME=<repo-or-deploy-dir> ILINK_DATA_DIR=<data-dir> \
  python3 wechat_window_check.py

# 3. cron 主动推送：旧 wx-bot 调用原样换路径
ILINK_HOME=<repo-or-deploy-dir> ILINK_DATA_DIR=<data-dir> \
  ./wx-send-shim.sh send --binding muse --to <user_id> --text - <<'EOF'
推送正文
EOF
```

可选环境变量：`ILINK_PYTHON`（默认 `python3`）、
`ILINK_ENV_FILE`（代理等变量文件，cron/systemd 不继承 shell 环境）、
`ILINK_PROACTIVE_LIMIT`（默认 10，实际最多发 9 条、留 1 条不用）。

每日「保活」由主人另一台设备定时发送精确文本 `保活`；发送脚本
必须先校验会话标题再输入，校验不过不发（防误发到别的会话）。
