# 生产嫁接层（production graft）

上游 `ilink.py` + hook/daemon 解决「能收发」；这一层解决「长期跑
不烧配额、不被保活消息吵醒、旧 cron 不用改」。背景与拓扑见
[`docs/production-fusion.md`](../../docs/production-fusion.md)。

| 文件 | 作用 |
| --- | --- |
| `keepalive_prefilter.py` | hook 唤醒前扫 pending 队列：精确「保活」静默移除、刷新推送窗口、重置配额账本 |
| `wx-send-shim.sh` | wx-bot 兼容接口的主动推送：配额账本（默认 10 条/窗口，9 条警告、满额 exit 3 拒发）、失败落日志、绝不盲重试 |

## 接线

```bash
# 1. hook 命令链：wake 之前先预过滤（ILINK_DATA_DIR 与桥一致）
ILINK_DATA_DIR=<data-dir> python3 keepalive_prefilter.py <state-dir>/ilink-pending.json

# 2. cron 主动推送：旧 wx-bot 调用原样换路径
ILINK_HOME=<repo-or-deploy-dir> ILINK_DATA_DIR=<data-dir> \
  ./wx-send-shim.sh send --binding muse --to <user_id> --text - <<'EOF'
推送正文
EOF
```

可选环境变量：`ILINK_PYTHON`（默认 `python3`）、
`ILINK_ENV_FILE`（代理等变量文件，cron/systemd 不继承 shell 环境）、
`ILINK_PROACTIVE_LIMIT`（默认 10）。

每日「保活」由主人另一台设备定时发送精确文本 `保活`；发送脚本
必须先校验会话标题再输入，校验不过不发（防误发到别的会话）。
