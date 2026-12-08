# botkeep-slot-watcher

Botkeep（botkeep.cloud）共享主机的**空位监视器** —— 给 `btpp05@gmail.com` 账号（Free 套餐 1 槽）抢一台实例。

## 为什么要挂这个

Botkeep 的免费实例是共享主机，容量经常满。满员时创建接口直接回：

```
POST /api/v1/panel/bots -> 503
{"detail":"No server capacity is available at the moment. Please try again later. No server has been created."}
```

对应的能力端点会给出全局标志：

```
GET /api/v1/panel/capabilities -> {"provisioning": false, "creationMessage": "No server capacity ...", ...}
```

账号本身没问题（`freeHosting.canCreate: true`、`botSlots: 1`），就是没空位。
空位放开的窗口很短，所以用本仓定时探，一放开就抢。

## 它做什么

1. 用 `BK_EMAIL` / `BK_PW` 登录 `api.botkeep.cloud`，取 csrf。
2. 读 `GET /api/v1/panel/dashboard`：
   - 目标实例 `btpp05-node1` 已在 → 收工（定时腿静默）。
3. 读 `GET /api/v1/panel/capabilities`：
   - `provisioning: false` → 容量仍满，收工（定时腿静默）。
4. `provisioning: true` → `POST /api/v1/panel/bots`（带 `Idempotency-Key`）建 `btpp05-node1`，
   轮询 dashboard 等实例落地，尽力 `actions/start`，然后把端点/域名推 Telegram。

## 通知纪律

| 情形 | 定时腿（source=cron） | 手动触发 |
|---|---|---|
| 容量仍满 | 静默 | 推一条 |
| 实例已存在 | 静默 | 推一条 |
| **抢到并建出实例** | **推** | **推** |
| 登录/接口失败 | 推（并 exit 1） | 推 |

## 定时腿

GA 原生 `schedule` 在本账号不 fire，唯一的腿是 **cron-job.org** 定时打
`workflow_dispatch`（`inputs.source=cron`），所以 workflow 里没有 `on: schedule`。
手动触发时 `source` 留空即可。

## Secrets

| 名字 | 值 |
|---|---|
| `BK_EMAIL` | btpp05 账号邮箱 |
| `BK_PW` | btpp05 账号密码 |
| `TG_BOT_TOKEN` | 告警 bot token |
| `TG_CHAT_ID` | 告警目标 chat id |

## 本地跑

```bash
BK_EMAIL=... BK_PW=... INPUT_SOURCE=manual python3 watch.py
```
