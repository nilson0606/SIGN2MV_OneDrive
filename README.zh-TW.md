# SIGN2MV

[English](README.md)

唱錄、AI 翻唱、歌詞 MV 合在一個在 Windows 本機執行的程式裡。

- **歌曲庫**：每首歌只要匯入一次（YouTube 或檔案），分離好的分軌所有工作區共用。
- **唱錄**：跟著音高提示唱、評分，錄整首或分段，錄音後處理。
- **AI 翻唱**：RVC 音色轉換（Applio）、多版本、快速混音、人聲分段處理、男女對唱、訓練自己的音色模型。
- **MV**：用音檔直接出片（快速 MV），或用照片和歌詞做 1080p 60fps 歌詞 MV（Whisper 對齊、卡拉 OK 變色）。

歌曲、錄音和模型都在這台電腦上處理，不會上傳。唯一的例外是 MV 的**雲端 AI 生圖**：要用自己的 API 金鑰開啟，開了之後，畫面描述和你放進去的定妝照會送到你選的服務。（匯入 YouTube、下載和檢查更新會連網，但不會送出你的東西。）

## 快速開始（Windows 10／11）

1. 下載 **[SIGN2MV.zip](https://github.com/nilson0606/SIGN2MV_OneDrive/releases/latest/download/SIGN2MV.zip)**（永遠是最新發布的版本；版本清單在 [Releases](https://github.com/nilson0606/SIGN2MV_OneDrive/releases)）。
   解壓縮前，在 ZIP 上按右鍵 →「內容」，最下面有「解除封鎖」就勾起來按「確定」。
   接著按右鍵 →「解壓縮全部…」，目的地選 `D:\`，就會得到 `D:\SIGN2MV`。路徑只能有英文和數字。電腦不需要先裝任何東西。
   解壓縮後雙擊資料夾裡的 `MANUAL.html`，安裝前就能先看完整手冊。
2. 雙擊 `install.bat`。它會把 Python、AI 程式和模型下載到這個資料夾裡（第一次約 10 GB）；中斷了就再執行一次。
   如果 Windows 跳出「Windows 已保護您的電腦」，按「其他資訊」→「仍要執行」。
3. 雙擊 `start.bat`，程式會用獨立視窗開在 `http://127.0.0.1:9700`。
4. 在程式裡：**歌曲庫** → 新增歌曲 → 從 YouTube 或檔案匯入，接著就可以唱錄、做 AI 翻唱或做 MV。

程式不附任何歌曲，也不附音色模型：歌曲由你自己匯入；音色模型用自己的聲音訓練，或匯入你有權使用的模型。

Python、模型、快取、暫存檔全部裝在這個資料夾裡，不會裝到 C 槽。如果資料夾在 OneDrive 裡，`runtime` 和可以重新下載的模型會放在 OneDrive 外面（預設是同一顆硬碟的 `SIGN2MV_runtime`），避免大量同步。

完整手冊（含一步一步的新手入門）在 `web/manual/`（英文為主版本，另有繁體中文翻譯）。還沒安裝時雙擊資料夾裡的
`MANUAL.html` 打開，裝好後按程式上方的 **操作手冊 ↗** 也能打開。有問題請到 [GitHub Issues](https://github.com/nilson0606/SIGN2MV_OneDrive/issues) 回報。

## 更新到新版

更新只要把新版的檔案**覆蓋**到原本的資料夾，你的歌曲、錄音、音色模型和設定都不會被動到。

1. 在 SIGN2MV 右上角按 **全部關閉**，等視窗關掉。
2. 下載 **[SIGN2MV.zip](https://github.com/nilson0606/SIGN2MV_OneDrive/releases/latest/download/SIGN2MV.zip)**，在 ZIP 上按右鍵 →「內容」→ 勾「解除封鎖」→「確定」（沒有這個勾選框就略過）。
3. 解壓縮到任何暫存位置（例如「下載」資料夾），會得到 `SIGN2MV` 資料夾。
4. 打開這個新的 `SIGN2MV`，全選（Ctrl + A）、複製，貼到原本的安裝資料夾（放 `start.bat` 的那個），跳出詢問時選「**取代目的地中的檔案**」。
5. 雙擊 `start.bat`，在首頁「系統狀態」下面按 **檢查更新**，顯示「已是最新版」就完成了。

想知道有沒有新版，隨時都可以按 **檢查更新**：它會告訴你是不是最新版，有新版時會附上下載連結（只查詢，不會自動下載或覆蓋）。

`library`、`models`、`runtime`、`config` 不在 ZIP 裡，不會被蓋掉。只有 [CHANGELOG](CHANGELOG.md) 寫要重跑 `install.bat` 時才需要重跑；不確定時跑一次也沒有壞處，已經裝好的部分會略過。每次改了什麼，都寫在 [CHANGELOG](CHANGELOG.md)。

## 系統需求與限制

- Windows 10 或 11（64 位元）。目前不支援 macOS 和 Linux。
- 第一次安裝約下載 10 GB，全部放在程式資料夾裡；之後的歌曲與作品也放在同一個資料夾，請多留空間。
- AI 工作（分離、音色轉換、訓練、Whisper）有 NVIDIA 顯示卡時用 CUDA，沒有就用 CPU（慢很多）。開發時用的是
  RTX 4060 Laptop（8 GB）。
- 訓練音色模型實際上需要 NVIDIA 顯示卡：AMD、Intel 等其他顯示卡不會被用來跑 AI，訓練會改用 CPU，可能慢到無法完成。
- MV 編碼依序試 NVIDIA（NVENC，驅動 570 版以上）、AMD（AMF）、Intel（Quick Sync）顯示卡，都不行才用 CPU；
  安裝程式會寫出哪一種可以用。
- 唱錄需要麥克風（建議戴耳機）。

## 使用規範

只匯入你有權使用的歌曲與錄音。YouTube 匯入使用 yt-dlp，請遵守你所在地區的 YouTube 規範。只對你有權使用的聲音
使用音色模型，也不要把轉換後的聲音當成別人真的唱的。

## 授權

本專案以 MIT 授權發布（見 `LICENSE`）。安裝程式下載的第三方程式與模型保有各自的授權，見 `THIRD_PARTY.md`。
