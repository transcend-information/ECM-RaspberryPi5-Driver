
````markdown
# 📷 Camera Installer for Raspberry Pi

一款為 Raspberry Pi 設計的 **相機驅動安裝精靈**，支援一鍵安裝、卸載與驅動切換。  
目前支援 **GC2093**、**IMX675** 兩款感測器，並支援：
  - CLI Dry-run 模式（`-n|--dry-run`，預覽不執行）  
  - 動態偵測 `/boot/firmware/config.txt` 或 `/boot/config.txt`  
  - 自動清理 7 天前的舊日誌  
  - `.deb` 安裝包 與 GUI 向導 (`camera-wizard`)
  - **固定使用 `raspberrypi/libcamera` 的 `v0.5.2+rpt20250903` 作為基底版本，由安裝腳本自動 checkout**

---

## 🚀 特色功能

- 🧙 圖形化安裝精靈 (`camera-wizard`)
- ✅ 支援 GC2093 / IMX675 驅動切換與安裝
- 🔄 overlay 切換自動處理
- 🛠 支援 CLI Dry-run (`-n|--dry-run`)
- 🗂 動態偵測 config 檔路徑
- 🧹 自動清理 7 天前舊日誌
- 📦 提供 .deb 安裝包，支援桌面捷徑與主選單整合
- 📄 詳細安裝記錄與錯誤日誌輸出

---

## 🔧 libcamera 版本策略

- 本專案會從 `https://github.com/raspberrypi/libcamera.git` 取得原始碼。  
- 安裝腳本 **不再追隨 upstream `main` 分支**，而是固定 checkout 至：
  - `LIBCAMERA_TAG = v0.5.2+rpt20250903`
- 每次執行 `build_libcamera.sh` 會：
  - 確認 `libcamera/` 存在，否則自動 `git clone`  
  - 透過 `git fetch --all --tags` 更新 tags  
  - `git checkout` + `git reset --hard` 到 `v0.5.2+rpt20250903`  
  - 套用 `drivers/` 與 `libcamera_patch/` 中的 JSON / cam_helper / sensor properties 變更，並重新 build + install  
- 安裝 Log 中會額外記錄 `git describe --tags --always` 的輸出，方便日後追蹤實際使用的 libcamera 版本。

---

## 🛠 安裝方式

### A. 使用 `.deb` 安裝包（推薦）

```bash
sudo dpkg -i camera-installer_1.0.0_arm64.deb
````

安裝後，您可以直接在桌面主選單或終端機執行：

```bash
camera-wizard
```

### B. 原始碼安裝方式

```bash
tar zxvf camera-installer-1.0.0.tar.gz
cd camera-installer-1.0.0
make wizard
```

---

## 📋 常用指令一覽

```bash
make env-check         # 環境檢查
make wizard            # 啟動安裝精靈
make port-gc2093       # 安裝 GC2093 驅動
make port-imx675       # 安裝 IMX675 驅動
make switch-gc2093     # 切換至 GC2093 overlay
make switch-imx675     # 切換至 IMX675 overlay
make rollback          # 回滾 libcamera 修改
make uninstall         # 卸載驅動與復原設定
make release           # 打包 tar.gz 版本
make deb               # 打包 .deb 套件
make clean             # 清除 build/Log 等暫存檔
```

---

## 🗂 專案結構簡介

```bash
camera-installer/
├── Makefile                  # 一鍵執行入口 (make env-check, wizard, port-*, clean…)
├── VERSION                   # 當前版本號
├── README.md                 # 本說明文件
├── CHANGELOG.md              # 版本更新日誌
├── scripts/                  # 所有安裝與邏輯腳本
│   ├── common.sh             # 共用：日誌、錯誤捕捉、Dry-run、權限檢查
│   ├── env_check.sh          # 環境檢查
│   ├── build_libcamera.sh    # libcamera build
│   ├── install_driver.sh     # 通用驅動安裝腳本
│   ├── install_all.sh        # 一鍵全量安裝
│   ├── uninstall_drivers.sh  # 驅動卸載
│   ├── rollback.sh           # libcamera 回滾
│   ├── one_click.sh          # CLI 分發腳本
│   ├── switch_sensor.sh      # overlay 切換
│   └── wizard.sh             # whiptail 向導
├── drivers/                  # 感測器驅動檔案 (gc2093, imx675)
├── libcamera_patch/          # libcamera 修改檔
└── debian/                   # .deb 打包描述檔案
├── camera-installer_1.0.0_arm64.deb  # 打包後的 .deb 安裝包
└── camera-installer-1.0.0.tar.gz      # 打包後
```

---

## 🖥 桌面整合功能

若使用 `.deb` 安裝，會自動新增：

* `/usr/bin/camera-wizard`：快捷啟動指令
* `/usr/share/applications/camera-wizard.desktop`：桌面圖標
* 可從開始選單搜尋「Camera Installer」直接啟動

---

## 📜 版本更新

請參考 [`CHANGELOG.md`](./CHANGELOG.md) 了解每個版本的變更細節。

目前版本：`1.0.2`
發布日期：2025-11-17
libcamera 基底版本：`v0.5.2+rpt20250903`（raspberrypi/libcamera）
---

## 🧑‍💻 開發者指引

```bash
make release     # 打包 tarball
make deb         # 打包 Debian 安裝包
# 查看目前安裝的 libcamera 版本
pkg-config --modversion libcamera
# 查看專案記錄的 installer / libcamera 版本（需在專案根目錄）
make info    # 若你在 Makefile 中有新增 info target
```

可手動複製 `.deb` 至測試環境並執行 `sudo dpkg -i ...` 測試功能是否正常。

---
