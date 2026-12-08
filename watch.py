#!/usr/bin/env python3
"""Botkeep 空位监视器 —— btpp05 账号的免费槽位。

背景：Botkeep 共享主机经常满员，POST /api/v1/panel/bots 回 503
"No server capacity is available at the moment"。本脚本定时探
`/api/v1/panel/capabilities` 的 `provisioning`，一旦放开就把
`btpp05-node1` 建出来并尽力启动。

外部定时腿：cron-job.org -> workflow_dispatch（本账号 GA 原生 schedule 不 fire）。
通知纪律：定时腿没动静就静默；**建成功**、或任何失败，才推 Telegram。

环境变量（Actions secrets / dispatch inputs）：
  BK_EMAIL / BK_PW      btpp05 账号凭据（必需）
  BK_BOT_NAME           默认 btpp05-node1
  TG_BOT_TOKEN / TG_CHAT_ID  可选，告警推送
  INPUT_SOURCE          cron = 定时腿（无事静默），其他 = 手动（推结果）
"""
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE = "https://api.botkeep.cloud"
REPO_URL = "https://github.com/btpp03/botkeep-slot-watcher"
BOT_NAME = os.environ.get("BK_BOT_NAME", "btpp05-node1").strip() or "btpp05-node1"
EMAIL = os.environ.get("BK_EMAIL", "").strip()
PW = os.environ.get("BK_PW", "").strip()
SOURCE = (os.environ.get("INPUT_SOURCE", "manual") or "manual").strip()
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/145.0 Safari/537.36")
BJ = timezone(timedelta(hours=8))

INDEX_JS = """const http = require('http');
const port = Number(process.env.SERVER_PORT || process.env.PORT || 3000);
http.createServer((req, res) => {
  res.writeHead(200, {'content-type': 'text/plain'});
  res.end('botkeep btpp05 node up on ' + port + '\\n');
}).listen(port, '0.0.0.0', () => console.log('listening on ' + port));
"""

PKG_JSON = json.dumps({
    "name": BOT_NAME, "version": "1.0.0", "private": True,
    "main": "index.js", "scripts": {"start": "node index.js"},
}, indent=2)


def log(*a):
    print(datetime.now(BJ).strftime("%H:%M:%S"), *a, flush=True)


def tg(text):
    tok = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat = os.environ.get("TG_CHAT_ID", "").strip()
    if not tok or not chat:
        log("tg skipped (no creds)")
        return
    data = json.dumps({"chat_id": chat, "text": text,
                       "disable_web_page_preview": True}).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % tok,
                                 data=data, headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            log("tg ok", r.status)
    except Exception as e:
        log("tg failed:", e)


cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
csrf_holder = {"v": ""}


def req(path, method="GET", body=None, idem=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("User-Agent", UA)
    r.add_header("Accept", "application/json")
    r.add_header("Origin", "https://botkeep.cloud")
    r.add_header("Referer", "https://botkeep.cloud/app")
    if data is not None:
        r.add_header("Content-Type", "application/json")
        if csrf_holder["v"]:
            r.add_header("X-CSRF-Token", csrf_holder["v"])
    if idem:
        r.add_header("Idempotency-Key", idem)
    try:
        with op.open(r, timeout=60) as x:
            return x.status, x.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:
        return -1, repr(e)


def jload(s):
    try:
        return json.loads(s)
    except Exception:
        return {}


def login():
    st, b = req("/api/v1/auth/login", "POST", {"email": EMAIL, "password": PW})
    if st != 200:
        return st, b
    st, b = req("/api/v1/auth/session")
    if st == 200:
        csrf_holder["v"] = jload(b).get("csrf_token", "") or ""
    return st, b


def dashboard():
    st, b = req("/api/v1/panel/dashboard")
    return (st, jload(b)) if st == 200 else (st, None)


def capabilities():
    st, b = req("/api/v1/panel/capabilities")
    return (st, jload(b)) if st == 200 else (st, None)


def make_bot():
    body = {
        "name": BOT_NAME, "platform": "general", "runtime": "nodejs", "runtimeVersion": "24",
        "sourceType": "blank", "repository": "", "archiveName": "", "branch": "main",
        "startCommand": "npm start", "tokenProvided": False,
        "resources": {"memoryLimitMb": 512, "cpuLimitPercent": 50, "storageLimitMb": 512},
        "seedFiles": [
            {"path": "/index.js", "content": INDEX_JS},
            {"path": "/package.json", "content": PKG_JSON},
        ],
    }
    return req("/api/v1/panel/bots", "POST", body, idem=str(uuid.uuid4()))


def find_bot(d):
    for b in (d or {}).get("bots", []):
        if b.get("name") == BOT_NAME:
            return b
    return None


def fail(msg):
    log("FAIL:", msg)
    tg("❌ Botkeep 空位监视器 | %s | 来源:%s | %s" % (msg, SOURCE, REPO_URL))
    sys.exit(1)


def main():
    if not EMAIL or not PW:
        log("FATAL: BK_EMAIL / BK_PW 未配置")
        sys.exit(2)

    st, b = login()
    if st != 200:
        fail("登录失败 HTTP %s %s" % (st, b[:160]))
    log("login ok, csrf", "set" if csrf_holder["v"] else "NONE")

    st, d = dashboard()
    if d is None:
        fail("dashboard 读取失败 HTTP %s" % st)

    acc = d.get("account") or {}
    slots = ((acc.get("planLimits") or {}).get("botSlots"))
    bots = d.get("bots") or []
    log("slots", slots, "| bots", [x.get("name") for x in bots])

    if find_bot(d):
        log("bot already exists -> nothing to do")
        if SOURCE != "cron":
            tg("ℹ️ Botkeep | %s 已存在，无需动作 | 来源:%s | %s" % (BOT_NAME, SOURCE, REPO_URL))
        return 0

    if slots is not None and len(bots) >= slots:
        fail("槽位已满 (%d/%d) 但目标实例不存在" % (len(bots), slots))

    st, caps = capabilities()
    if caps is None:
        fail("capabilities 读取失败 HTTP %s" % st)

    if not caps.get("provisioning"):
        msg = (caps.get("creationMessage") or "no capacity").strip()
        log("no capacity:", msg)
        if SOURCE != "cron":
            tg("⏳ Botkeep | 容量仍满，继续等 | %s | 来源:%s | %s" % (msg[:120], SOURCE, REPO_URL))
        return 0

    log("provisioning OPEN -> creating", BOT_NAME)
    created = False
    last = ""
    for attempt in range(3):
        st, out = make_bot()
        last = "%s %s" % (st, (out or "")[:160])
        log("create attempt", attempt, "->", last)
        if st in (200, 201, 202):
            created = True
            break
        if "capacity" in (out or "").lower():
            log("capacity gone mid-flight; stop")
            break
        time.sleep(5)

    if not created:
        log("create not accepted:", last)
        if SOURCE != "cron":
            tg("⏳ Botkeep | 探测到容量但建号未成功 | %s | 来源:%s | %s"
               % (last[:140], SOURCE, REPO_URL))
        return 0

    # 等实例落到 dashboard 上
    bot = None
    for i in range(20):
        time.sleep(6)
        st, d2 = dashboard()
        bot = find_bot(d2 or {})
        if bot:
            log("bot appeared:", bot.get("id"), bot.get("status"))
            break
    if not bot:
        tg("⚠️ Botkeep | 建号接口已接受，但 dashboard 未见实例 | 来源:%s | %s"
           % (SOURCE, REPO_URL))
        return 0

    bid = bot.get("id") or ""
    st, out = req("/api/v1/panel/bots/%s/actions" % bid, "POST", {"action": "start"})
    log("start ->", st, (out or "")[:120])

    for i in range(15):
        time.sleep(8)
        st, d3 = dashboard()
        cur = find_bot(d3 or {})
        if cur and cur.get("status") == "running":
            bot = cur
            break

    dom = ((bot.get("managedDomain") or {}).get("hostname")) or ""
    net = ((bot.get("network") or {}).get("allocations") or [{}])
    ep = ""
    try:
        st, raw = req("/api/v1/panel/bots/%s/network" % bid)
        allocs = (jload(raw) or {}).get("allocations") or []
        if allocs:
            ep = "%s:%s" % (allocs[0].get("host"), allocs[0].get("port"))
    except Exception:
        pass

    log("created", bid, bot.get("status"), ep, dom)
    tg("✅ Botkeep 空位抢到 | %s 已建 (%s) | 端点 %s | 域名 %s | 来源:%s | %s"
       % (BOT_NAME, bot.get("status"), ep or "-", dom or "-", SOURCE, REPO_URL))
    return 0


if __name__ == "__main__":
    sys.exit(main())
