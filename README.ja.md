# SoftBank Air ターミナル 6 用 OpenWrt インストーラー

[English](README.md) · [ローダーの仕組み（英語）](loader/README.md) · [ビルドと技術資料（英語）](BUILDING.md) · [出所とライセンス（英語）](PROVENANCE.md)

**SoftBank Air ターミナル 6** に、**未署名の標準 OpenWrt（`sysupgrade.bin`）** を導入・保守するためのインストーラーです。本体を分解せず、SP Flash Tool もメーカー署名鍵も使いません。

> **公開状況:** 本文書は **Installer `2.0.0` / Loader `1.1.3` の候補パッケージ**（未公開）を対象としています。書き込み操作を行う前に、[動作確認状況と制限事項](#動作確認状況と制限事項)を必ず確認してください。

## 最初に必要なもの

- **SoftBank Air ターミナル 6** — 初回導入には純正 Slot B と Linux `5.4.x` が必要です。純正ファームウェアの版番号だけでは拒否しません。カーネルモジュールや機器構成にも依存するため、未検証の版での動作は保証できません。
  モジュールのビルド基準は Linux `5.4.238` です。末尾識別子付きの 5.4 系も判定を通りますが、他版の ABI 互換性は未確認です。強制ロードは行いません。
- **パソコン（macOS / Windows / Linux）** — Python 3.9 以降とブラウザ。Python 標準ライブラリのみで動作し、`pip install` や管理者権限は不要です。
- **USB-TTL シリアル変換アダプター**（CP2104 等） — ルーター**底面の micro-USB ポート（SIM スロット横）**へ配線します。ここには生の TTL UART（`115200 8N1` / `D-`: RX / `D+`: TX / `GND`: GND）が出ています。**通常の micro-USB ケーブルで PC と直結しないでください**（故障の原因になります）。
- **LAN ケーブル** — PC とルーターの **LAN1** を直結します（他の機器やハブを挟まないでください）。
- **OpenWrt イメージ** — Air ターミナル 6 用の `sysupgrade.bin` と配布元の **SHA-256**。USB 校正値を eFuse から、PCIe リビジョンを SoC レジスタから直接取得するビルドを選んでください（参照リビジョン: `8bb33fda0b`）。純正ファームウェアのタグに依存する旧イメージは使えません。

## どれを選ぶか迷ったら

### 2 種類のバックアップ

| 種別 | 取得タイミング | 用途と注意点 |
|---|---|---|
| **導入前純正バックアップ**（`pre-install-stock`） | OpenWrt・ローダー導入前（初回ウィザードが自動更新設定を変える前に自動取得） | **純正ファームウェアへ戻すための正本です。** インストーラーの外に大切に保管してください。校正データ・MAC・Wi-Fi 認証情報を含むため**非公開で管理**してください。 |
| **メンテナンススナップショット**（`maintenance-snapshot`） | OpenWrt またはローダー導入後 | 保守作業前に現在の純正領域（`gpt-front`, `gpt-back`, `boot0`, `boot1`, `p2` を除く `p1`–`p43`）を保全します。**OpenWrt 領域（`p44`–`p46`）は含まず、純正復元には使えません。** |

どちらも `.bin.gz` 46 ファイル＋`manifest.json`（`version: 1`）＋`SHA256SUMS` の計 48 ファイルで構成されます。圧縮後の保存先と復元時の一時領域に、それぞれ 4 GiB 以上の空き容量を確保してください。

### 主な操作の選び方

| やりたいこと | 使う操作 | ポイント |
|---|---|---|
| はじめて OpenWrt を入れる | **OpenWrt をインストール**（GUI）または `device-setup` | FOTA 設定を変える前に `pre-install-stock` を保存し、`p43` 分割・書込み・ローダー導入・Slot B 選択をまとめて行います。 |
| 普段の OpenWrt 更新（設定保持） | 標準 `sysupgrade`（LuCI / SSH） | パーティション構成・`p46`・**Slot B のローダーは変わりません**。 |
| 設定を初期化して入れ直す | **OpenWrt を再インストール（初期化）** または `device-reflash` | ローダーを照合した上で `p44`/`p45` を更新・初期化します。純正領域・ローダー・`p46`・起動スロットと retry 回数は保持します。 |
| 起動ローダーだけを更新する | **起動ローダーを更新** または `device-loader-update` | `2.0.0` は同梱版への更新専用です（旧版退避フォルダーや `--restore-kit` はありません）。旧版ローダーからの移行時に使います。 |
| 次回の起動先や retry を変更する | **起動スロットを変更** または `device-boot-slot` | OpenWrt 領域に触れず、優先スロット（`a`/`b`）の切替や未完了起動回数（retry）のリセットだけを行います。 |

---

## バージョン確認と既存環境

### 3 つの確認方法

1. **PC 側のパッケージ（オフライン）:** ブラウザ画面の上部に両方表示されます。端末へ接続せずコマンドでも確認できます。
   ```sh
   python3 installer/air6-install.py --version
   python3 installer/air6-web-ui.py --version
   ```
   どちらも `Air6 Installer 2.0.0 (Loader 1.1.3)` と表示します。
2. **Slot B に保存されたローダー（メンテナンス画面 / `device-inspect`）:** `p39` overlay 内の `VERSION` ファイルを読んで表示します。旧版には版情報がない場合（`unversioned`）があり、破損や不正なファイルは `invalid` / `unreadable` と出ます。**版番号の一致だけではファイル内容の正当性は確認できない**ため、更新前に **起動ローダーを更新**（または `device-loader-update --dry-run`）でキット全体の SHA-256 を照合してください。
3. **今回起動したローダー（OpenWrt 起動後）:** `/proc/cmdline` の **`air6_loader.version=1.1.3`** を確認してください。この値はローダー本体に埋め込まれており、ディスク上の `VERSION` ファイルではなく「実際に今回の起動を実行した版」を示します。

### 保存済みと起動中の版が異なる場合・表示がない場合

- **保存済みと起動中が異なる:** 現在の起動後に `p39` のローダーが更新された状態です。再起動すると保存済みの新しい版で起動します。
- **`air6_loader.version=` が出ない:** 旧版ローダーはこの項目を付けないため、表示の有無だけで旧版の番号を特定することはできません。**起動ローダーを更新**（または `device-loader-update --dry-run`）で全体の SHA-256 を確認してください。

### 旧版ローダーからの移行

- **`v1.0.0` のローダーのまま、直接取得方式の OpenWrt イメージへ更新しないでください。** PC 側インストーラーの更新や `sysupgrade` では Slot B のローダーは更新されず、LuCI / SSH からの更新では互換性チェックも行われません。
- [MT7996 Wi-Fi の温間再起動時リセット](loader/README.md#hardware-quiesce-and-handoff)は Loader `1.1.0` に含まれます（`v1.0.1` にはありません）。
- 更新元はキット全体の SHA-256 で確認します。対応するのは、確認済みの版番号なしの旧版と Loader `1.1.0`、`1.1.2` です。同梱版と一致すれば書き込みません。未知のキットや破損したキットは更新できません。

---

## かんたん手順（Web GUI）

### 1. インストーラーを起動する

ランタイムを含む配布パッケージ一式を使ってください（ソースコードのみのチェックアウトには実行体が含まれません）。

- **macOS:** **`Start Installer (macOS).command`** を実行します。開く前に配布元を確認し、開発ツールの案内が出たら Python を導入してください。
- **Windows:** **`Start Installer (Windows).bat`** を実行します（Python 3.9 以降と USB-UART ドライバが必要。ファイアウォール許可は直結 LAN に限定。リンク断中に固定 IPv4 が出ない場合は手入力するか、接続後に再検出してください）。
- **Linux:** Python 3.9 以降で **`Start Installer (Linux).sh`** を実行します（`dialout` / `uucp` 権限、ModemManager、ファイアウォールを確認してください）。

ブラウザ操作中はターミナルウィンドウを閉じないでください。画面右上で **EN / 日本語** を切り替えられます。

### 2. OpenWrt をインストールする

> **注意:** 書き込み中は絶対に電源を切らないでください。取得した `pre-install-stock` バックアップは、インストーラーの外に非公開で保管してください。

ホーム画面で **OpenWrt をインストール** を選び、画面の案内どおり進めます。

1. **準備:** USB-TTL アダプターを底面の micro-USB ポートへ配線し、**LAN1** を PC に直結します。有線 LAN は固定 IP `192.168.3.250`、サブネットマスク `255.255.255.0`、ゲートウェイ空欄に設定します。
2. **接続:** 検出された UART ポートと LAN IP を確認し、**接続して検査** を押します。画面に案内が出たら電源ケーブルを抜き差しします（メンテナンスモード起動まで約 90 秒）。
3. **イメージ:** `sysupgrade.bin` を選び、必要に応じて期待 SHA-256 を貼り付けます。
4. **構成:** 下表からレイアウトを選びます。純正ログが 512 MiB を超えている場合は案内に従って `p43` を増やします。カーネル領域（`p44`）も調整できます（推奨: `max(64 MiB, FIT サイズの 1.5 倍)`、4 MiB 切り上げ）。
5. **バックアップ:** **新しい**フォルダーを指定します。自動更新設定を変更する**前に**、`pre-install-stock` バックアップを保存します。
6. **実行:** 内容を確認して開始します。**インストール完了** が出るまで電源と両ケーブルを外さないでください。
7. **完了:** USB 変換アダプターを外してルーターを再起動し、PC の有線 LAN を **DHCP（自動）** に戻します。約 1 分後に [http://192.168.1.1](http://192.168.1.1) を開いて初期設定を行います（LuCI なしのイメージは `ssh root@192.168.1.1`）。

### ストレージ構成

| 領域 | 4 分割（標準） | 3 分割 | 用途 |
|---|---|---|---|
| **純正ファームウェア（保護）** | 変更しない | 変更しない | ブートローダー、Slot A/B 純正領域、校正データ |
| **純正設定・ログ**（`p43`） | 512 MiB *（調整可）* | 512 MiB *（調整可）* | 純正ファームウェアの設定・診断ログ |
| **OpenWrt カーネル**（`p44`） | 推奨 64 MiB *（調整可）* | 推奨 64 MiB *（調整可）* | カーネルと DTB の FIT |
| **OpenWrt システム**（`p45`） | 512 MiB | 約 2.4 GiB | SquashFS rootfs、パッケージ、設定 |
| **OpenWrt ユーザー領域**（`p46`） | 約 1.9 GiB（ext4） | — | `sysupgrade` でも保持される保存領域 |

通常の `sysupgrade` はパーティションサイズを変更しないため、将来のイメージも既存の `p44`/`p45` に収まることを確認してください。

---

## 復旧・メンテナンス

ホーム画面の **復旧・メンテナンス**（**準備 → 接続** は共通）から 8 つの操作が使えます。

- **バックアップを作成** — 新規フォルダーへバックアップ（未導入なら `pre-install-stock`、導入済みなら `maintenance-snapshot`）を保存し、全ファイルを自動検証します。
- **純正ファームウェアに戻す** — `pre-install-stock` バックアップから OpenWrt（`p44`–`p46`）とローダーを削除し、`p39` overlay・`p43`・GPTを戻します（現在の NV 領域は保持）。
- **バックアップから選択して復元** — 反対側の純正スロット稼働中に、同一端末バックアップから `p25`/`p26`、`p38`/`p39`、または同サイズの `p43` を選んで戻します。 正常な復旧スロットが稼働中かつ優先で、retry 3 だけが障害の場合、GUI は反対側の復元計画に復旧スロットの再選択を含めます。技術詳細で両側の変化を確認してください。承認後に p1 の両側の回数をクリアし、自動再起動はしません。差分がなければ書き込みません。再選択後の検査で停止した場合も p1 の変更は残ります。CLI では別途 `device-boot-slot` を実行します。
- **起動ローダーを更新** — Slot B のキットを SHA-256 照合し、レビュー済み旧版であれば同梱の Loader `1.1.3` に更新します。
- **OpenWrt を再インストール（初期化）** — `sysupgrade.bin` を書き直して設定を初期化します（純正領域・ローダー・`p46`・起動設定は保持）。
- **起動スロットを変更** — 次回の優先スロットを選び、起動成功が記録されている両スロットの試行回数をクリアします。今と同じ起動先を選んでも、試行回数をクリアできます。
- **対応イメージを書き込む** — Slot A 復旧を確認した OpenWrt `sysupgrade.bin`、または個別の期待 SHA-256 を付けた純正領域を書き込みます。公開版では暗号署名の検証は行いません。
- **純正ファームウェアの自動更新（FOTA）** — Slot A / B の自動更新状態を確認・ブロック・許可します。

**片方のスロットが壊れた場合**は、正常な側の純正 early shell から「選択復元」を使います。B から A（`p26`・`p25`）、A から B（`p39`・`p38`）を修復できます。rootfs を書き戻した場合は、そのスロットの自動更新を無効にします。起動イメージだけの復元や変更のない rootfs では、自動更新の設定を変更しません。

**復元前に**、純正ファームウェアの更新や設定の復元が保留中でないことを、復元元のユーザーデータも含めて確認してください。インストーラーではすべての保留状態を検出できません。純正復帰では Slot A を変更しません。Slot B の自動更新は、復元直前かバックアップ時のどちらかで無効なら、復元後も無効です。再開するには FOTA 設定で許可してください。`p26` や `p39` を丸ごと選択復元すると、そのスロットの設定も置き換わります。互換性の検査で停止した場合は元のバックアップを変更せずに保管してください。

ユーザー領域（`p46`）のみのフォーマットは CLI（`device-format-data`）で実行します。

---

## 起動の仕組み・トレードオフ・復旧方法の違い

1. **署名済み Slot B が先に起動** — 純正 LK が Slot B（Linux `5.4.x`）を検証して起動します。
2. **`S00` が条件を確認して `kexec` で切替** — 純正 Wi-Fi やデータサービス起動前に環境を検証し、`p44` の FIT を読み込み、必要なメモリ予約・温間時の MT7996 リセット・電源ドメイン停止を経て OpenWrt（`p45`）へ引き継ぎます。
3. **起動未完了なら純正側へ戻る** — 温間再起動のたびに Slot B の `retry` が増え、OpenWrt 起動完了時（`START=99`）に `0` へ戻ります。`retry = 3` に達すると `S00` が `kexec` をスキップし、純正 Slot B をそのまま起動します。

**起動に失敗し続けたら、再起動を繰り返さないでください。** たとえば、温間再起動で failsafe に入り（`retry = 1`）、もう一度再起動すると、`2` でも OpenWrt に戻れます。正常起動すれば `0` に戻ります。純正 B も起動を完了できず、`4` のまま次の起動を迎えると、端末が Slot A を選ぶことがあります。電源の抜き差しではカウンターが増えない場合があります。

純正 A が通常起動すると、B の失敗回数が 4 以上の場合や A 自身の起動成功が未記録の場合に、B の自動修復を要求します。FOTA を無効にしていても、B のローダーが置き換わり、OpenWrt が自動起動しなくなる可能性があります。正確な書き換え範囲は未確認です。導入前バックアップを保管し、障害時は通常起動を続ける前に UART から純正の early shell で状態を確認してください。

電源投入から起動完了までの詳しい流れと保守の注意点は **[loader/README.md](loader/README.md)**（英語）を参照してください。

### 主なトレードオフ

- **起動時間（約 60〜65 秒）:** 純正 Slot B を経由して `kexec` で起動します。
- **約 15.4 MiB の動的 DMA メモリを保持:** `kexec` では純正側が確保した MDMA RX ページ（参照機で約 15.4 MiB。固定プラットフォーム予約領域とは別）を安全に解放できません。
- **純正領域が eMMC に残る:** ブートローダー・Slot A/B 純正領域・縮小後の `p43` を保護するため、OpenWrt に使えるのは `user_data` から確保した約 2.5 GiB です。
- **純正自動更新のブロックが必要:** Slot B が OTA 更新されると `p39` 内のローダーが上書きされる恐れがあります。

### failsafe・RESET・純正復元の違い

| 仕組み | 起きること | OpenWrt とローダー | 使う場面 |
|---|---|---|---|
| **OpenWrt failsafe** | OpenWrt 起動初期に物理 `LEVEL` ボタンで突入。書き込み overlay と `bootcount`（`START=99`）をスキップし、`retry` はクリアされません。 | 残る | SSH 不可時にネットワークや UCI 設定を直す。 |
| **RESET / 電源入れ直し** | Preloader → LK から再起動します。温間リセットでは通常 `retry` が進みますが、冷間電源断では増えない場合があります。 | 残る（書込み中でなければ） | ハングからの復帰、failsafe からの離脱。 |
| **純正復元** | `pre-install-stock` から `p39` overlay・`p43`・GPTを復元します。 | **消去される**（`p44`–`p46` とローダー） | OpenWrt を削除して純正状態へ戻す。 |

*（冷間電源断の繰り返しだけでは自動復帰を保証できません。`retry` の厳密な条件は [loader/README.md](loader/README.md#boot-counter-and-fallback) を参照してください。）*

---

## コマンドライン（CLI）での操作

Web UI をオプション付きで起動する例：

```sh
python3 installer/air6-web-ui.py --no-browser --port 8766
```

`installer/air6-install.py` は UART 操作や電源入れ直しを自動で行いません。UART（`115200 8N1`）から純正 early shell に入り、PC 側（`<HOST_IP>`、例 `192.168.3.250`）と同じサブネットで `eth0` を有効にしてから、各コマンドが出力する `Bootstrap:` 行をルーターへ貼り付けてください。

### 純正 early shell の入り方

1. 電源を入れ、`app gem_boot` が出たら **`Ctrl+C`** を押して LK プロンプト（`] `）で止めます。
2. early shell を起動します。
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. `# ` プロンプトで `eth0` を有効にします（`192.168.3.0/24` の例）。
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```

### 主なコマンド

```sh
# 端末の読み取り専用検査
python3 installer/air6-install.py device-inspect \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 初回導入（pre-install-stock 保存・自動更新ブロック・導入・Slot B 選択）
# 3 分割にする場合は --p43-sectors 1048576 を指定し --p45-sectors を省略
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# バックアップのオフライン検証
python3 installer/air6-install.py device-verify ./air6-stock-backup --json

# 起動ローダーの確認と更新（同梱版専用。2 つのハッシュは --dry-run の結果から転記）
python3 installer/air6-install.py device-loader-update --dry-run \
    --listen <HOST_IP> --runtime installer-runtime/bin
python3 installer/air6-install.py device-loader-update \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --current-sha256 CURRENT_SHA256 --target-sha256 TARGET_SHA256

# OpenWrt クリーン再インストール（純正領域・ローダー・p46・起動設定は保持）
python3 installer/air6-install.py device-reflash \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# OpenWrt ユーザー領域（p46）のみフォーマット
python3 installer/air6-install.py device-format-data \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 次回起動スロットの切替（a または b）、または優先スロット再指定による retry リセット
python3 installer/air6-install.py device-boot-slot --slot a \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 純正自動更新の確認・変更（status / disable / enable）
python3 installer/air6-install.py device-fota --mode status \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 純正復元（version 1 の pre-install-stock バックアップ専用）
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen <HOST_IP> --runtime installer-runtime/bin
```

対話実行では内容確認後に `YES` と入力します。`--plan` は PC 内の確認のみ、`--live-plan` は書込みなしで実機計画と `plan_digest` を返します。同じ入力に `--plan-digest` を添えて実行すると、計画が変化していた場合に停止します。

### 高度な復旧操作（CLI）

CLI と Web 画面で確認する条件は共通です。詳しくは [BUILDING.md](BUILDING.md#3-device-operations--transactions) を参照してください。

実機プレビューでは書き込みを許可しません。ただし、純正の通常起動前に early shell に入るための再起動でも、起動試行回数が増えることがあります。起動先を切り替えても、次回起動までは現在のスロットで動作します。

純正 A の early shell に入った状態で純正 B のカーネルだけを調べたい場合は、復元プレビューで `p38` だけを選びます。B のルートファイルシステムとローダーは書き込み対象から外れ、`p39` の純正 SquashFS 部分は照合されます。「変更なし」で確認できるのは、カーネルがバックアップと一致することまでです。書き込み可能な領域の正常性は別途確認してください。照合に失敗したら、元のバックアップとチェックサムを変更せずに差異を調べてください。

- **`device-selective-restore`:** 正常で優先起動に設定された純正 early shell から `--backup DIR`、`--target`、`--recovery-slot` を指定します（A 稼働時は `slot-b` の `p39` → `p38`、B 稼働時は `slot-a` の `p26` → `p25`）。`p39` 全体の復元はローダーと設定も置き換え、`p43` はサイズ・位置が一致する場合に限ります。
- **`device-image-write`:** `--target openwrt` では `--sysupgrade`、`--sha256`、`--plan-digest`、`--recovery-slot a` が必須です。純正ターゲットでは `--backup DIR`、`--recovery-slot`、対象ごとの `--part PART FILE SHA256` を指定します（短い Android v2 boot はゼロ埋め、rootfs は保存時の SquashFS/ext4 境界維持が必須、`p43` は選択復元専用）。暗号署名や起動可否は検証しません。
- **Slot A からの修復:** A 稼働時の `device-reflash`、OpenWrt ペア `device-image-write`、`device-loader-update` には、対応する Slot B シェルで取得した `--recovery-backup DIR` が必要です。
- **事前確認と起動先非変更:** いずれも `--plan-digest` と明示確認が必須で、起動制御（`misc`）は変更しません。

> **終了コード `6`:** 書き込みが始まった可能性があります。**電源を切らずに**バックアップを保持し、領域構成と起動状態を確認してください。自動で再試行してはいけません。

オフラインディスク操作を含む全オプションは `python3 installer/air6-install.py --help` で確認できます。

---

## 動作確認状況と制限事項

### Loader `1.1.0` での実機確認結果

以下は旧版での結果です。同梱版の確認結果は次の節にあります。

Air ターミナル 6 実機 1 台（純正 Slot B `1.01.46` / Slot A `1.01.52`、OpenWrt RC1 `8bb33fda0b`、macOS Apple Silicon ホスト）で確認：

- **CLI:** 読み取り専用検査、`maintenance-snapshot` バックアップと `device-verify`、レビュー済み旧版から `1.1.0` への同梱限定 `device-loader-update`、同一版の no-op dry run、SSH での **`/proc/cmdline` `air6_loader.version=1.1.0` 表示確認**、および **物理 `LEVEL` ボタンでの failsafe 往復 1 回**（`retry 1 → 2 → 通常起動 → 0`、`CRNG 0.000000 s`、`KASLR enabled`）。
- **Web GUI:** 起動・ループバック保護、USB-UART / LAN 検出、既存 Early Shell への自動接続と検査、導入済み端末ガード、**復旧・メンテナンス 8 操作すべてのプレビュー／検証（書込みなし）**、および GUI からの読み取り専用 `maintenance-snapshot` バックアップ 1 回。

### Loader `1.1.2` での実機確認結果

同じ端末で、Web 画面からローダーを `1.1.0` から `1.1.2` に更新しました。再確認では更新対象がなく、Slot B から OpenWrt が起動しました。起動中に `LEVEL` ボタンを押して failsafe に入り、再起動で OpenWrt に戻ると試行回数もクリアされました（1 → 2 → 0）。

RAM 起動とインストール済み環境の両方で、ウォッチドッグの更新を止めると端末が再起動し、OpenWrt に戻りました。電源停止の試験でも、観測中に勝手に再起動することはなく、電源を入れ直すと起動しました。書き込み中の電源断は試していません。

純正 A・B が共に正常な端末で、CLI による起動先の切り替えと、純正 A の early shell からの復元プレビューを確認しました。対象は B のカーネル単独と、B のカーネルとルートファイルシステムの両方です。イメージは書き込んでいません。B を再び選択すると、起動情報は試験前と一致しました。B の Linux が起動する前に A を選ぶ試験には、別の UART 試験ツールを使いました。

### Loader `1.1.3` での実機確認結果

同じローダーを同梱した以前のインストーラーで、Slot B からの OpenWrt 起動とローダーの版表示 `1.1.3` を確認しました。Windows 11 では、改訂後の Web 画面から、すでに 4 パーティション構成で運用している端末に OpenWrt を再インストールしました。再起動後、Loader `1.1.3` で Slot B から起動することを確認しました。初回導入と純正環境への復元は、以前のインストーラーで確認した結果です。

### オフラインと ARM64 Linux VM での確認

- 初回導入、OpenWrt の再インストール、データ領域の初期化、FOTA 設定変更、純正復元、選択復元の書き込み、外部イメージの書き込み、A からの修復。
- 同期失敗やローダーファイル破損時の動作、カーネルへのローダー版の引き渡し、3 GiB の転送と読み戻し。
- macOS でのホスト単体テストおよびオフライン headless Chrome による GUI 確認。

### 旧版での実機確認結果

- **`v1.0.1` ローダー（1 台）:** インプレース更新、設定保持 `sysupgrade`、無人起動、起動未完了後の純正 Slot B 復帰と OpenWrt 再起動。
- **旧版インストーラー:** macOS での 4 分割／3 分割導入・純正復元・各保守操作。Windows 11 でのランチャー起動、Web GUI、COM 自動検出（CP210x）、early shell 接続、直結 LAN 通信、Slot A/B 切替。

### 実機未確認

- 起動できない B を A から修復する操作、選択復元の実書き込み、純正復元を含むローダー更新以外の GUI 書き込み。
- Windows 11 での `2.0.0` 初回導入・純正復元のフル通し実行。
- Loader `1.1.2` での実際のカーネル停止からの復旧、書き込み中の電源断からの復旧、連続した failsafe への進入。
- Windows 10、Intel Mac、Linux 実機（手元環境なし。Linux は ARM64 VM のみ検証）。
- 他の Air ターミナル 6 ハードウェアリビジョンや他の純正ファームウェアバージョン。
