# muse-relay 設計筆記：讓 Muse 聽得見討論串

日期：2026-12-07
狀態：v1——監聽器只聽、寫 queue；Muse 讀 queue、回覆、派工給 Rex。監聽器已部署在 Mac mini（launchd 常駐）。

## 為什麼要重改

現在的 Muse 只會「發」不會「聽」。Discord 上的 bot 是 REST API
呼叫：開頻道、發訊息、開討論串都行，但串裡有人回話，Muse 要等
到有人截圖轉達才知道。Sammy 在 OTT-406 討論串回「對 沒錯」，
Muse 完全沒反應。輪詢 REST 也救不了：又慢又浪費，而且永遠是
「隔一段時間才發現」，不是即時。

正確的解法是 Discord Gateway WebSocket 長連線：Discord 主動把
新訊息推進來，延遲不到一秒。這正是 openab 的做法，我們借它的
監聽模式，## 架構（v1，2026-12-07 Sammy 確認）

```
Discord 討論串 (3mi-dev)
  → Gateway WebSocket → 監聽器（Mac mini 常駐，只聽、不回）
    → 寫進 queue 檔 ~/.local/share/muse-relay/inbox.jsonl（Mac mini 內建碟）
      → Muse（雲端 VM）每 2 分鐘用 SSH 讀 queue
        → Muse 看懂內容，在串裡用真的話回覆、判斷要不要動手
        → Sammy 講「開工」→ Muse 用 SSH 跑 rex，把任務送進該卡的 Rex session
          → Rex 裡的 Claude Code 寫程式、開 PR
        → Muse 定期 rex capture 看進度，做完把結果和 PR 連結貼回討論串
```

三層各管一件事：

1. **耳朵（監聽器，`listener/listener.py`）**：只負責聽和轉交。3mi-dev
   及其討論串裡有人（非 bot）講話，就寫一行進 queue 檔。**不回任何
   話**（寫檔失敗時的系統通知除外，見下面）。純標準函式庫，零依賴。
2. **大腦（Muse，雲端 VM）**：讀 queue、理解、在串裡回覆、決定要不要
   派工、追進度、回報結果。Muse 的 VM 只能對外連線，所以是 Muse 來
   拿（SSH 讀檔），不是監聽器推過去；監聽器也不用持有通往 Muse 的金鑰。
3. **手（Rex session，Mac mini）**：只負責寫程式。Muse 透過 SSH 執行
   `rex send` 派工、`rex capture` 看進度。

回覆速度：Muse 每 2 分鐘讀一次，所以 Sammy 講話後**大約 1–2 分鐘**才
會有回覆，不是即時。

## Inbox queue（監聽器 → Muse）

### 位置

- 檔案：Mac mini 上的 `~/.local/share/muse-relay/inbox.jsonl`
  （`/Users/openbot/.local/share/muse-relay/inbox.jsonl`）。
- 放內建碟，不放 `~/code`：`~/code` 在 USB 外接碟，launchd 啟動的
  監聽器寫不進去（實測 Operation not permitted）。
- 目錄權限 700、檔案 600，只有 openbot 帳號讀得到。Muse 用 SSH 以
  openbot 身分讀。
- 可用環境變數 `LISTENER_INBOX` 改位置（測試用）。

### 格式

- JSON Lines：UTF-8，**一行一則訊息**，每行以 `\n` 結尾。內容裡的換行
  會被 JSON 轉成 `\n`，所以一則訊息永遠只佔一行。
- 只追加、不改寫、不截斷。監聽器用 `O_APPEND` 一次寫入整行再 `fsync`。
- 順序＝監聽器收到的順序。
- v1 不輪替檔案（一則約 0.5–1 KB，一年也只有幾十 MB）。之後要輪替會
  把舊檔改名成 `inbox-YYYYMMDD.jsonl` 再開新檔，下面「怎麼讀」的大小
  檢查已經涵蓋這種情況。

| 欄位 | 型別 | 說明 |
|---|---|---|
| `v` | 數字 | 格式版本，目前是 `1`。看到不認得的版本就先不要處理，回報 |
| `id` | 字串 | Discord 訊息 id，**去重的鍵** |
| `ts` | 字串 | Discord 的訊息時間（ISO 8601，UTC） |
| `received_at` | 字串 | 監聽器收到的時間（ISO 8601，UTC，秒） |
| `guild_id` | 字串 | 伺服器 id（太空MI `1320784060892708904`） |
| `channel_id` | 字串 | 訊息所在的頻道 id；在討論串裡就是**討論串 id**，回覆就發到這裡 |
| `is_thread` | 布林 | `true`＝在 3mi-dev 的討論串裡；`false`＝在 3mi-dev 頻道本身 |
| `thread_name` | 字串或 null | 討論串名稱，例如 `OTT-406 AdMob 接入 admin.3mi.ai`；頻道本身是 null |
| `card` | 字串或 null | 從討論串名稱開頭解析出的卡號（大寫），例如 `OTT-406`；沒有卡號是 null |
| `author_id` | 字串 | 發話人的 Discord 使用者 id |
| `author_name` | 字串 | 發話人的帳號名（username），例如 `sammylintw9` |
| `author_display` | 字串或 null | 發話人的顯示名稱，例如 `Sammy` |
| `is_sammy` | 布林 | 發話人是不是 Sammy（`598355002972700738`）。派工只看這個 |
| `content` | 字串 | 訊息全文，不截斷 |
| `attachments` | 陣列 | 附件，每個是 `{"url", "filename"}`；沒有就是 `[]` |
| `reply_to` | 字串或 null | 如果是「回覆某則訊息」，被回覆的訊息 id |

範例（實際是一行）：

```json
{"v": 1, "id": "1579372942473826359", "ts": "2026-12-07T05:44:12.996000+00:00", "received_at": "2026-12-07T05:44:13+00:00", "guild_id": "1320784060892708904", "channel_id": "1579363635199737970", "is_thread": true, "thread_name": "OTT-406 AdMob 接入 admin.3mi.ai", "card": "OTT-406", "author_id": "598355002972700738", "author_name": "sammylintw9", "author_display": "Sammy", "is_sammy": true, "content": "確定再跟我說", "attachments": [], "reply_to": null}
```

### 哪些訊息會進 queue

- 會：3mi-dev 頻道本身，和 3mi-dev 底下的討論串裡，**非 bot** 發的新訊息。
- 不會：bot 發的訊息（包括 Muse 自己、Hermes）、其他頻道、訊息編輯、
  刪除、表情回應。
- 監聽器斷線時 Discord 會在重連（resume）時補送漏掉的事件；斷太久
  無法 resume 的話，那段時間的訊息會漏掉。Muse 有疑慮時可以用 REST
  讀該串的歷史訊息對一下。

### 去重

- 監聽器端：已寫入（或排隊等寫入）的訊息 id 記在狀態檔
  （`~/muse-relay-runner/listener/.listener-state.json`，保留最近 500 個），
  重連、重啟都不會再寫一次。
- 但「寫進 queue 之後、狀態檔存好之前」剛好當掉的話，重啟後可能
  重複一行。所以 **Muse 端一定要用 `id` 去重**，不能假設每行都不同。

### Muse 怎麼讀

1. 記住上次讀到的位元組位置 `offset`（第一次是 0）和已處理過的 `id`。
2. 用 SSH 讀新增的部分：
   `ssh macmini 'f=~/.local/share/muse-relay/inbox.jsonl; [ -f "$f" ] && stat -f %z "$f" && tail -c +<offset+1> "$f"'`
   （第一行是檔案大小）。
3. 如果檔案大小比 `offset` 小（檔案被換掉），把 `offset` 歸零重讀，
   靠 `id` 去重。
4. 只處理以 `\n` 結尾的完整行；最後一行沒有換行就先不動，下次再讀。
   `offset` 只往前推到最後一個完整行的結尾。
5. 用 `id` 跳過處理過的訊息。
6. **Muse 只讀不寫**，不要改、不要清這個檔。

### 寫檔失敗怎麼處理

- 寫入失敗（磁碟滿、權限被收回、目錄被刪等）時，這則訊息會留在記憶體的
  待寫清單，也存進狀態檔的 `pending`，監聽器重啟也不會掉。
- 每 30 秒重試一次。恢復後依原本順序寫回 queue，`received_at` 保留
  第一次收到的時間。
- 每次故障只在**第一則寫不進去的訊息所在的討論串**貼一次系統通知：
  「（系統）訊息寫不進 Muse 的佇列，Muse 暫時看不到這裡的新訊息，我會
  一直重試。」讓 Sammy 知道 Muse 沒有在裝死。這是監聽器唯一會發的話。
- 記錄：`~/Library/Logs/muse-relay.log` 和 `~/muse-relay-runner/listener/listener.log`
  會有 `inbox write failed`（故障開始）和 `inbox writable again`（恢復）。

## Muse 端的規則（2026-12-07 和 Sammy 確認）

- **開工詞**：`is_sammy` 為 true 且內容以「開工」開頭，才派工給 Rex。
  討論的部分 Muse 在串裡直接回覆，不送 Rex。
- **只有 Sammy 能觸發派工**：其他人的話 Muse 可以回，但不派工。
- **開工之後**：到 Rex 回報做完之前，Sammy 在同一串的話都轉進同一個
  session（補充、修正方向）。做完之後要再講一次「開工」才會再派工。
- **卡號 → repo**：查下面的對照表；查不到就在串裡問，不猜。

  | 卡號 | repo（Mac mini 上） |
  |---|---|
  | OTT-406 | `~/code/admin.3mi.ai` |

- **session 名稱**：卡號小寫＋討論串名稱裡卡號後面的第一個字（小寫，
  只取英文和數字），例如 `OTT-406 AdMob 接入 admin.3mi.ai` → `ott-406-admob`。
  第一個字不是英文或數字時就只用卡號，例如 `ott-406`。
- **開新 session**：`rex new <名稱> --cwd <repo> -- claude --permission-mode auto`
  （自動模式：一般動作自己做，危險動作會被擋；卡在等授權時 Muse 在串裡
  通知 Sammy）。Rex 在 Mac mini 上的位置是 `~/.local/bin/rex`，**不是**
  `/usr/local/bin/rex`；SSH 非互動執行時 PATH 可能沒有它，請寫完整路徑。
  Rex 的 session 標籤前面有時會多一個 `▸ `，比對名稱時要去掉。
- **送文字**：`rex send -s <session> '<文字>'` 之後要再 `rex send-key -s <session> enter`
  才會送出。
- **合併、送審**：永遠只在 Sammy 於串裡點頭後才做。

 Sammy 於串裡點頭後才
   做，listener 自己絕不按合併。

## 跟 Hermes 怎麼分工

- **Hermes**：維持現況，繼續聽它原本在聽的東西。不要動它的
  設定，也不要搶它的頻道。
- **Muse listener**：只聽 `3mi-dev` 頻道及其討論串（白名單寫死
  在程式裡），其他頻道一律不理。
- **不要兩個 bot 在同一串搶著回**：listener 直接忽略所有 bot
  發的訊息（`author.bot == true` 就跳過），所以 Hermes 講話
  不會觸發 Muse，Muse 講話也不會觸發自己。真的需要兩個 bot
  合作時，由人 @ 對方才算數。
- 未來如果 Hermes 也要進 3mi-dev 的串，用 openab 的規則：
  單 bot 的串免 mention，多 bot 的串要指名才回。

## 常駐方式（Mac mini 上跑）

- 開發在 `~/code/muse-relay`（外接碟）；常駐服務跑內建碟的另一份
  `~/muse-relay-runner`（同一個 GitHub repo 的 clone），因為 launchd
  讀不到外接碟。更新：push 到 GitHub → `git -C ~/muse-relay-runner pull`
  → `launchctl kickstart -k gui/$(id -u)/ai.3mi.muse-relay`。
- 啟動：`~/Library/LaunchAgents/ai.3mi.muse-relay.plist`（KeepAlive、
  RunAtLoad，重開自動起來）→ `~/.local/bin/muse-relay-listener`。
- token：啟動器每次啟動時用 1Password 服務帳號 Maimini-agent 讀
  `MUSE_DICORD_TOKEN`（vault「MacMini 用的」），只放進行程的環境變數。
  **不寫進 repo、plist、任何檔案，也不貼在 Discord 或對話裡。**
- log：`~/Library/Logs/muse-relay.log`（launchd 的輸出）、
  `~/muse-relay-runner/listener/listener.log`。只記 3mi-dev 範圍內的
  訊息 id 和發話人，不記內容；內容只在 queue 檔裡。

## 安全邊界

- 監聽器只有「聽」和「寫 queue」，沒有寫程式、沒有合併、沒有送審、
  沒有花錢，也不碰 Rex。
- queue 檔裡的話會叫醒 Muse，而 Muse 能操作 Rex，所以 queue 檔只能由
  監聽器寫。目錄 700、檔案 600；Muse 只讀不寫。派工只認 `is_sammy`。
- 工作目錄白名單：Rex session 只能開在各 App 的 repo 目錄，
  不要給整台機器。
- token 外洩處理：如果 token 不小心進了 log 或 repo，立刻到
  Discord Developer Portal 按 Reset Token，換新的再放回 Mac mini，
  舊的就失效了。

## 進度與下一步

- [x] 監聽器：Gateway 連線、心跳、斷線重連、resume、討論串過濾、
  bot 訊息忽略、去重。
- [x] 部署到 Mac mini：launchd 常駐（KeepAlive、RunAtLoad），token 從
  1Password 服務帳號讀，實測 OTT-406 串講話 1 秒內收到。
- [x] v1：監聽器不再回制式短句，改寫 queue；寫檔失敗會暫存、重試、
  通知一次。測試全過。
- [ ] Muse 端：每 2 分鐘 SSH 讀 queue、回覆、開工派工、`rex capture`
  追進度、做完貼回結果和 PR 連結。
- [ ] 定期提醒：在討論串裡問「這張卡什麼時候送審」。

## 參考

- openab：https://github.com/openabdev/openab
  （Gateway 監聽、一串一 session、cron、多 bot 規則；不接 Rex、
  不從 Linear 開串）
- Discord Gateway 文件：https://discord.com/developers/docs/topics/gateway
- 現有 REST helper：`discord/bin/discord.py`（curl，token 以
  「Bot + token」形式存在安全連接）
