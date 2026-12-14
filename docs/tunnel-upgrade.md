# Checking a tunnel before a change and after rollback

A tunnel can carry the operator's SSH connection. Keep a working independent login
open, schedule a brief interruption and make one change at a time. The normal
restart takes about 20–40 seconds. A failed switch can take longer. Check for
ongoing upgrades, backups and settings jobs on the host before starting.

## Record the instance

Run as the service owner. These checks read the local user manager, the Quadlet
source, its runtime CID file and selected Podman metadata. They do not stage an
upgrade, start services, query public routes or read the tunnel volume.

```bash
python3 scripts/verify-instance.py woow-cf-tunnel
python3 scripts/verify-instance.py second-tunnel --unit second-route.service
```

Replace the second example with the actual container and user service. The command
checks an active user service and a running container against Quadlet's
`%t/%N.cid`. It prints the source path and SHA-256, unit, container name, container
ID and local image ID. Keep the receipt private. If the service is managed another
way, the source is unknown or the IDs disagree, stop and identify the real manager.
A matching image alone cannot establish that two containers have the same owner,
data, port assignments or public routes.

## Standard installation

1. Keep the old checkout and image available. Record the previous receipt and
   whether `~/.config/woow-cf-tunnel/package-dir` exists. Use a separate clean
   checkout of the reviewed commit. Keep the same owner and volume.
2. Follow the [upgrade procedure](../README.md#upgrade). Save the run directory,
   backup location, image ID of the new build and baseline. Even `--prepare-only`
   can build and back up data. Confirm the backup and its checksum before switching.
3. After the watchdog confirms success, compare the running image with the build.
   Pass the complete local image ID, not a tag, registry digest or abbreviated ID.

   ```bash
   python3 scripts/verify-instance.py woow-cf-tunnel --image-id "$expected_image_id"
   tests/smoke.sh
   ```

4. Check the Cockpit package version and documentation, the actual public entry,
   and any other existing entry. Connections, HTTP behaviour and the route map
   must match the intended baseline. A successful ID check alone does not verify
   routing, authentication or tunnel health.
5. For an active watchdog use `scripts/upgrade.sh abort "$run"`. After a committed
   switch, use `scripts/upgrade.sh --rollback "$run"` for that exact run. Check
   the final status, previous image ID, source checksum, Cockpit pointer and
   routes again. A recreated container normally has a different container ID.
   Unit rollback does not restore the data volume. Do not overwrite data to
   address a unit or checkout mismatch.

## A separately managed tunnel

Identify its own source of truth, unit, data mount, GUI and metrics ports, routes
and backup method. Preserve its previous definition and image. Obtain a recoverable
backup for that instance before using **its own** deployment process. Verify its
new image ID with the second command above plus `--image-id`, then check its
own readiness and public entry and recheck the first tunnel. If any check fails,
revert that instance through its manager and verify its original image, definition
and routes. Leave it unchanged when that procedure is unknown.

The standard install, backup and upgrade scripts target WOOW's units and volume.
Setting `NEW_UNIT` or `NEW_CONTAINER` alone cannot retarget those operations.
Rolling back a separate web frontend also leaves its tunnel unchanged.

## 繁體中文

遠端重啟可能中斷目前的 SSH。請先實際登入一條獨立的備援路徑，核對在途操作、鎖和可用時段。
一般重啟約中斷 20–40 秒，失敗回復可能更久。一次處理一條隧道。

1. 以服務擁有者執行上方的唯讀命令。第二個範例請替換為真實的容器和使用者單元名稱。
   工具會比對執行中的容器和 Quadlet 的 CID 檔案，輸出單元、來源路徑、來源雜湊及完整容器和
   映像 ID。請在主機上妥善保存紀錄。來源不明、管理方式不符或 ID 對不上時，先停止變更。
2. 保留舊目錄、舊映像和原指標狀態，在獨立乾淨的目錄執行[標準升級](../README_zh-TW.md#升級)。
   即使只執行 `--prepare-only`，也可能建置和備份。核對備份與校驗碼，保留本次交易路徑。
3. 切換後用 `--image-id` 比對新建置的完整本機映像 ID，並核對健康、設定頁版本、說明、
   連線數、路由和兩個入口。共用相同映像的兩個容器仍可能有不同的資料、通訊埠和管理工具。
4. 監看期間可針對本次交易執行 `scripts/upgrade.sh abort "$run"`。定案後如需回復，
   執行 `scripts/upgrade.sh --rollback "$run"`。重新核對舊映像 ID、來源雜湊、設定頁指標
   和入口。重建後容器 ID 可能變更。回復單元不會還原資料卷。
5. 另一條隧道需另查實際管理來源、資料掛載、通訊埠、路由和備份方式。保留原單元及映像，
   確認該實例可以回復，再用它自己的流程切換。驗收時也要確認第一條隧道正常。若失敗，
   用其原管理工具回復並比對原始紀錄。來源不明時保留現狀。只改 `NEW_UNIT` 或
   `NEW_CONTAINER` 不能改變標準安裝器和備份工具的管理範圍。回復前端也不會回復隧道。
