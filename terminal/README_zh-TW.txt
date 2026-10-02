Transcend | ECM For Raspberry Pi
版本：ecm-terminal-0.1.1-rc3
狀態：工程測試候選版；尚不可發給合作方。

用途
----
在 Raspberry Pi 桌面的 Terminal 執行：
    bash install.sh
主選單可獨立安裝、切換、更新影像軟體、檢查、驗證、預覽／拍照及診斷。
還原保留於命令列；主選單暫不顯示第 8 項。
新使用者預設英文；輸入 9 開啟語言選單：繁體中文／English。
選擇會記住供下次啟動，升級保留已儲存的語言偏好。
安裝操作會列出計畫，輸入 1 開始；需要時由 sudo 要求管理員密碼。
工具不自動重開機、不卸載正在使用的 Driver，也不在檢查時啟動相機。

本版內容與範圍
--------------
ECM100 / GC2093：使用已在參考 Pi 出圖的 660 MHz 成品。
目標 Pi 5 / aarch64 / Kernel 6.12.25+rpt-rpi-2712，單相機 CSI1。
驗證模式 1928 x 1088 / RAW10；實際畫面仍需在本次環境測試。
ECM300 / IMX675：rc3 互動選單暫時隱藏；命令列安裝、切換與原配套保留。
使用者已確認 2026-10-01 原配套可出圖；本工具已核對原檔 SHA。
原 IMX675 沒有版本字串，以 SHA256、srcversion 及 Kernel 辨識。
不包含 396 MHz 配套。
兩款 sensor 的新安裝器、Transcend 路徑切換及還原尚待實機驗證。
libcamera 成品已移除除錯區段，仍須重新驗證出圖；IPA 及簽章維持成對。

安裝前與安裝後
--------------
1. 可先執行 bash install.sh check。
2. bash install.sh plan 只顯示預計變更，不部署。
3. 選「一鍵安裝／更新相機」：重新檢查、校驗、備份、部署及檢查。
4. 成功部署不等於已出圖；依提示重開，再選「驗證開機結果」。
5. 選「預覽／拍照」，人工確認畫面、顏色、亮度及穩定性。
6. 如需換接實體模組，先正常關機並斷電，勿帶電插拔。

相同、不同或不明來源
------------------
檔案校驗一致可沿用；版本／校驗不同或來源不明會列出並規劃備份替換。
成品相同但沒有本工具的安裝紀錄，只標示「來源未確認」。
一般版本差異只提醒；架構／核心不適用、缺件、ABI 不符、相機忙碌、
未支援的開機衝突或校驗失敗會停止相關安裝。診斷仍可使用。
切換只調整已完整安裝的相機設定；缺件時先要求安裝／修復。
更新 libcamera 是獨立操作，與完整安裝共用同一組成品與檢查。
此候選版需要已有 ABI 相容的 libcamera/rpicam 應用程式。
尚未提供完整乾淨系統的 rpicam-apps 或作業系統相依套件離線安裝。

主要位置
--------
Driver：/lib/modules/<kernel>/updates/transcend/gc2093.ko.xz
Overlay：/boot/firmware/overlays/gc2093_transcend.dtbo
開機：/boot/firmware/config.txt 及其納管的 include 設定
libcamera：manifest.json 列出的 /usr/local/lib、libexec、share 檔案
備份：/var/backups/ecm-terminal/<備份編號>
安裝收據：/var/lib/transcend-ecm/receipts
系統操作紀錄：/var/lib/transcend-ecm/logs
使用者操作紀錄：~/.local/state/transcend-ecm/logs
診斷預設：~/ECM-Reports
照片預設：~/Pictures/ECM

診斷與還原
----------
從選單匯出 ZIP，或：
    bash install.sh diagnose
需要含系統管理紀錄時：
    sudo bash install.sh diagnose --output /home/<使用者>/ECM-Reports
一般紀錄保留最近 20 次、總量上限 20 MiB；單次診斷有大小與時間限制。
診斷包含差異、Driver 身分、開機資訊、已遮蔽的錯誤和收集狀態。
照片、原始碼、私鑰、完整家目錄、完整環境變數及備份內容不自動打包。
部份資料權限不足會在 ZIP 中標記，不代表全部收集失敗。
還原使用本工具的備份編號；還原後依提示重開。
外部又改過檔案時會停止還原並要求檢查，避免直接蓋掉後續工作。

命令列範例
----------
    bash install.sh check --lang en
    bash install.sh check --details
    bash install.sh plan --sensor gc2093
    bash install.sh verify
    bash install.sh test --kind preview
    bash install.sh test --kind capture
    sudo bash install.sh install --sensor gc2093 --yes
    sudo bash install.sh update-runtime --sensor gc2093 --yes
    sudo bash install.sh restore --backup <備份編號> --yes
--yes 只省略操作者確認，不略過校驗或阻擋。

交付與授權
----------
此 ZIP 不包含 Sensor C/C++、DTS 或 libcamera 工程原始碼；安裝腳本仍可閱讀。
二進位交付不等於不可逆向，DTBO 也能反編譯。
licenses 內提供取得的授權文字。正式對外交付前仍須完成各組件授權、
對應原始碼提供方式及內部核准；本候選版沒有宣告可免除相關義務。
工程包與正式包的發布條件分開，尚未通過的條件列在 manifest.json。
