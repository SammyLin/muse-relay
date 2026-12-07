# muse-relay 設計筆記：讓 Muse 聽得見討論串

日期：2026-12-07
狀態：監聽器 MVP 已寫好、測試通過；尚未部署到 Mac mini。

## 為什麼要重改

現在的 Muse 只會「發」不會「聽」。Discord 上的 bot 是 REST API
呼叫：開頻道、發訊息、開討論串都行，但串裡有人回話，Muse 要等
到有人截圖轉達才知道。Sammy 在 OTT-406 討論串回「對 沒錯」，
Muse 完全沒反應。輪詢 REST 也救不了：又慢又浪費，而且永遠是
「隔一段時間才發現」，不是即時。

正確的解法是 Discord Gateway WebSocket 長連線：Discord 主動把
新訊息推進來，延遲不到一秒。這正是 openab 的做法，我們借它的
監聽模式，但不整套搬，因為 openab 不接 Rex、也不從 Linear 開串。

## 架構

```
Discord 討論串 (3mi-dev)
  → Gateway WebSocket → listener (常駐，跑在 Mac mini)
    → 判斷是哪張 Linear 卡（討論串名字就是卡號，例如 OTT-406 ...）
    → rex send 進對應的 Rex session（例如 ott-406-admob）
    → 定期 rex capture 看進度
    → 進度、PR 連結、圖片貼回討論串
```

分三層，互相獨立，壞一層不會拖垮全部：

1. **耳朵（listener，`listener/listener.py`）**：只負責聽和回。
   收到 3mi-dev 及其討論串的新訊息就記 log，並先回一句短確認
   （「收到，我看一下。」），讓人知道訊息沒掉進黑洞。純標準
   函式庫寫成，零依賴，Python 3 就能跑。
2. **腦（分派）**：下一版才做。規則很簡單：討論串名字開頭的卡號
   就是任務歸屬；沒有卡號的訊息先回覆問清楚，不亂猜。分派的
   動作就是 `rex send`，不需要改 Rex。
3. **手（Rex session）**：本來就在 Mac mini 上跑 Claude Code 寫
   程式、開 PR，不動。補上 Sammy 11:47 提的需求：session 做完
   要主動回報——做法是 listener 定期 `rex capture`（或 `rex wait`）
   檢查，做完就把結果貼回討論串，而不是等人問「好了嗎」。

## 訊息怎麼變成 Rex 任務

1. 討論串開好時，名字固定格式：`OTT-406 AdMob 接入 admin.3mi.ai`。
   卡號就是檔名，listener 用它找 session：`ott-406-admob`。
2. 串裡有人講話（非 bot）：listener 先回短確認，同時把訊息
   寫進該卡的待辦佇列（先用一個簡單的 JSON 檔，之後再換）。
3. 分派器把佇列裡的訊息用 `rex send -s <session> '...'` 送進
   Claude Code session。如果 session 還沒開，就 `rex new`
   開一個，工作目錄是該卡對應的 repo（例如 OTT-406 是
   admin.3mi.ai 的 repo）。
4. 每 2 分鐘 `rex capture -s <session>` 看一次狀態。Claude Code
   顯示 done、或 PR 連結出現在畫面上，就把摘要貼回討論串。
5. 合併、送審這種決定性的動作，永遠只在 Sammy 於串裡點頭後才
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

- 位置：OttoMacmini，`~/muse-relay/listener/`，用同一個 bot token。
- 啟動：`launchd` 的 plist（`~/Library/LaunchAgents/ai.3mi.muse-relay.plist`），
  `KeepAlive` 開著，Mac 重開自動起來；也可以先用 `nohup` 頂著。
- token 來源：Mac mini 上的環境變數或 `~/.config/muse-relay/token`
 （檔案權限 600），**絕對不要寫進 repo、不要寫進 plist、不要
  貼在 Discord 或對話裡**。部署時由 Sammy 在 Mac mini 上親手放
  好，Muse 這邊只確認程式能讀到。
- log：`listener.log`，用 `log rotate` 或定期清掉，不要讓它無限長大。
- 重啟：改程式後 `launchctl kickstart` 重啟即可；state 檔會讓它
  從斷線處 resume，不會重複回舊訊息。

## 安全邊界

- listener 只有「聽」和「回短確認」的權限邏輯，沒有寫程式、
  沒有合併、沒有送審、沒有花錢。所有對外動作都要 Sammy 在串裡
  點頭。
- 工作目錄白名單：Rex session 只能開在各 App 的 repo 目錄，
  不要給整台機器。
- token 外洩處理：如果 token 不小心進了 log 或 repo，立刻到
  Discord Developer Portal 按 Reset Token，換新的再放回 Mac mini，
  舊的就失效了。

## 今天的進度與下一步

- [x] listener MVP：Gateway 連線、心跳、斷線重連、resume、
  討論串過濾、bot 訊息忽略、去重、短回覆、log。
- [x] 測試：mock Gateway 整合測試全過（frame、過濾、一次回覆、
  bot 與重複訊息跳過）。
- [ ] 部署到 Mac mini：放程式、放 token、設 launchd、實測
  OTT-406 討論串講一句話 30 秒內有回應。
- [ ] 分派器：訊息 → Rex session（`rex send` / `rex capture`），
  做完主動貼回討論串。
- [ ] 定期提醒：cron 在討論串裡問「這張卡什麼時候送審」。
- [ ] 之後再把檔案整理進 `SammyLin/muse-relay` repo（不要直接推，
  等 Sammy 確認）。

## 參考

- openab：https://github.com/openabdev/openab
  （Gateway 監聽、一串一 session、cron、多 bot 規則；不接 Rex、
  不從 Linear 開串）
- Discord Gateway 文件：https://discord.com/developers/docs/topics/gateway
- 現有 REST helper：`discord/bin/discord.py`（curl，token 以
  「Bot + token」形式存在安全連接）
