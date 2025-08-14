# Changelog

## [1.0.1] – 2025-08-14
### Added
- `install_driver.sh`：對 **GC2093** 新增 **雙基底安裝**（`/lib/modules` 與 `/usr/lib/modules` 若為不同實體路徑則皆安裝），確保多種發行版或佈局下都能載入驅動。
- `check_installation.sh`：同時檢查 `/lib` 與 `/usr/lib` 兩個基底是否存在 `gc2093.ko(.xz)`，並在日誌中清楚列出各路徑檢查結果。

### Changed
- `install_driver.sh`：`depmod` 明確以 `uname -r` 指定版本，避免在不同環境造成索引不一致。
- `switch_sensor.sh`：優化 `config.txt` 切換流程，保留既有註解並維持時間戳備份命名規則；在既有 `dtoverlay=` 行存在時優先就地啟用，否則自動追加一行。
- 檔案：更新 `README.md` 的安裝檔案名稱與專案結構範例至 `1.0.1`，新增「雙基底安裝」與「overlay 切換行為」說明。

### Fixed
- 修正手動Copy路徑易誤寫風險：所有腳本安裝目標統一為 `.../kernel/drivers/media/i2c/`。
- `install_driver.sh`：IPA JSON 檢查邏輯改為「任一搜尋基底存在即視為找到」，降低不必要的重構機率。

## [1.0.0] – 2025-06-19
### Added
- 🎉 Initial release
- One-click installer for GC2093 and IMX675
- `make wizard`, `make port-*`, `make rollback`, `make uninstall`
- Desktop integration with `.desktop` icon and system menu
- Fully self-contained `.deb` packaging

### Changed
- Unified script logs under `Log/`
- Refactored `scripts/` with dry-run and mutex lock

### Fixed
- Proper overlay cleanup on uninstall
- Version check in `env_check.sh`

## [Unreleased]
### Added
- 抽取 `scripts/common.sh`，提供共用日誌、錯誤捕捉、Dry-run、動態路徑偵測、權限檢查
- 新增 CLI Dry-run 支援 (`-n|--dry-run`)
- 合併 `install_gc2093.sh` + `install_imx675.sh` 為 `install_driver.sh` 通用安裝腳本
- 重寫 `install_all.sh`：集中安裝依賴、libcamera build、驅動安裝、提示流程
- 重構 `one_click.sh`：簡化參數解析、使用 `install_driver.sh`
- 重構 `wizard.sh`：整合所有腳本流程、提升 GUI 使用體驗
- 重構 `switch_sensor.sh`：timestamped 備份、參數驗證、Dry-run 支援
- 新增日誌輪替：自動清理 7 天前舊日志

### Changed
- 更新 `README.md` 中的特色功能、專案結構、使用說明

### Removed
- 刪除重複的 `install_gc2093.sh` 和 `install_imx675.sh`（已由 `install_driver.sh` 替代）