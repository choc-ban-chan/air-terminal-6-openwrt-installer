# SoftBank Air ターミナル 6 用 OpenWrt インストーラー

[English](README.md) · [ビルドと内部仕様（英語）](BUILDING.md) · [出所とライセンス（英語）](PROVENANCE.md)

**SoftBank Air ターミナル 6** に、**未署名の標準 OpenWrt（`sysupgrade.bin`）** を導入・起動するためのインストーラーです。  
本体を分解せず、SP Flash Tool もメーカー署名鍵も使いません。

### 主な特徴

- **未署名の標準 OpenWrt を起動できる**  
  流出テスト鍵や専用書き換えツールに頼らず、純正ブートローダーの署名検証を保ったまま OpenWrt を起動します。
- **純正ファームウェアとブートローダーを保護**  
  純正ブートローダー・校正データ・読み取り専用の純正ファームウェア（Slot A/B）はそのまま残ります。
  起動フックとローダーは Slot B の書き込み可能領域にのみ配置され、バックアップから純正ファームウェアへ復元できます。
- **導入後は標準の `sysupgrade` で更新できる**  
  導入済みローダーに対応するイメージへは、LuCI や SSH から更新できます。
- **ブラウザ画面で迷わず実行できる（GUI＋CLI）**  
  煩雑な UART 操作、パーティション構成、バックアップ、復旧を自動化しています。

---

## 準備するもの

- **SoftBank Air ターミナル 6**  
  初回導入には純正 Slot B の `1.01.46`、Linux `5.4.238` が必要です。純正 Slot A の `1.01.52` からの B 修復条件は下記を参照してください。
- **パソコン（macOS / Windows / Linux）**  
  Python 3.9 以降とブラウザ。Python の標準ライブラリのみで動作するため、追加パッケージや管理者権限は不要です。
- **USB-TTL シリアル変換アダプター**（CP2104 等）  
  ルーター**底面の micro-USB ポート（SIM スロット横）**へ接続します。
  このポートには USB ではなくシリアル UART（`115200 8N1` / `D-`: RX / `D+`: TX / `GND`: GND）が直接出ています。
  **通常の micro-USB ケーブルでルーターと PC を直接接続しないでください**（故障の原因になります）。
- **LAN ケーブル**  
  PC とルーターの **LAN1** を直結します（間にハブや他の機器を入れないでください）。
- **OpenWrt イメージ**  
  Air ターミナル 6 用の **`sysupgrade.bin`** と配布元の **SHA-256** を用意してください。USB 校正値を eFuse から、PCIe リビジョンを SoC レジスタから直接取得する版が対象です。参照した OpenWrt のリビジョンは `8bb33fda0b` です。純正ファームウェアのタグに依存する旧イメージは使えません。

### バージョンの確認

画面上部にインストーラーと同梱ローダーの版を表示します。次のコマンドでも接続や画面の起動をせずに確認できます。

```sh
python3 installer/air6-install.py --version
python3 installer/air6-web-ui.py --version
```

メンテナンスの検査では Slot B に保存されたローダーの版を表示します。旧版には版情報がない場合があります。版番号だけでは内容の一致を確認できないため、更新前にローダーの比較を実行してください。

今回の起動に使った版は、OpenWrt 起動後に `/proc/cmdline` の `air6_loader.version=` で確認できます。保存先を更新しても次の起動までは変わりません。表示がない場合に旧版の番号は特定できません。この表示の実機確認は未実施です。

### すでに導入済みの場合

**v1.0.0 のローダーのまま、直接取得方式のイメージに更新しないでください。** PC 側のインストーラーを更新しても、OpenWrt の `sysupgrade` を実行しても、Slot B のローダーは変わりません。LuCI や SSH からの更新では、インストーラーの互換性チェックも行われません。

純正 Wi-Fi 使用後の再起動時に行う[無線チップの初期化](BUILDING.md#hardware-handoff)は同梱のローダーで行います。v1.0.1 にはこの処理がありません。

再インストールには同梱キットとの一致が必要です。対応する既知の版だけ、GUI と CLI でローダーを単独更新できます。未知の版や破損を検出したら作業を止めてください。

---

## かんたん手順（ブラウザ画面・推奨）

### 1. インストーラーを起動する

- **macOS**  
  **`Start Installer (macOS).command`** を実行します。
- **Windows**  
  **`Start Installer (Windows).bat`** を実行します *（Python 3.9 以降の事前インストールが必要）*。
- **Linux**  
  Python 3.9 以降を用意し、**`Start Installer (Linux).sh`** を実行します。

実行にはランタイムを含む一式が必要です。macOS では入手元を確認して開き、開発ツールの案内が出たら Python の導入状況を確認してください。Windows では USB UART ドライバーを準備し、ファイアウォールの通信許可は直結したネットワークに限定してください。リンク断中に固定 IPv4 が出ない場合は手入力するか、接続後に再検出してください。Linux では dialout / uucp の権限、ModemManager とファイアウォールを確認してください。

作業中はターミナルウィンドウを開いたままにしてください。  
画面右上で **EN / 日本語** を切り替えられます。

### 2. OpenWrt をインストールする

> **注意**: 書き込み中は絶対に電源を切らないでください。  
> 取得した純正ファームウェアのバックアップは、このフォルダーの外の安全な場所に保管してください（純正ファームウェアへ復元するときに必要です）。

ホーム画面で **OpenWrt をインストール** を選び、画面の案内どおりに進めます：

1. **準備**  
   USB-TTL シリアル変換アダプターを底面の micro-USB ポートへ接続し、**LAN1** を PC に直結します。
   PC の有線 LAN を固定 IP（`192.168.3.250` / サブネットマスク `255.255.255.0` / ルーター空欄）に設定します。
2. **接続**  
   自動検出された UART ポートと有線 LAN IP を確認して **接続する** を押します。
   案内が出たらルーターの電源ケーブルを抜き差しすると、自動でメンテナンスモードに入ります（約 90 秒）。
3. **イメージ**  
   `sysupgrade.bin` を選び、必要に応じて配布元の SHA-256 を貼り付けて照合します。
4. **構成**  
   ストレージ構成を選びます（下表参照）。
   必要に応じて OpenWrt カーネル（FIT）領域の容量も調整できます。
   純正ファームウェアの診断ログ等で 512 MiB を超えている場合は、案内に従って純正ファームウェア設定・ログの容量を増やしてください。
5. **バックアップ**  
   新しい保存先を指定してください。自動更新の設定を変更する前に純正環境を必ず保存します。圧縮率は端末ごとに異なるため、保存と復元用の一時領域にそれぞれ 4 GiB 以上の空きを推奨します。個体固有情報を含むので共有しないでください。

6. **実行**  
   内容を確認してインストールを開始します。
   完了画面が出るまで電源とケーブルは抜かないでください。
7. **完了**  
   USB ケーブルを外してルーターの電源を入れ直し、PC の有線 LAN を **DHCP（自動）** に戻します。
   約 1 分後、ブラウザで [http://192.168.1.1](http://192.168.1.1) を開いて OpenWrt の起動を確認し、LuCI で初期設定を行ってください。
   *（LuCI が含まれないイメージの場合は `ssh root@192.168.1.1` で接続してください。）*

### ストレージ構成

| 領域 | 4 分割（標準） | 3 分割 | 用途 |
|---|---|---|---|
| **純正ファームウェア（保護）** | 変更しない | 変更しない | 純正ブートローダー・純正ファームウェア A/B・校正データ |
| **純正ファームウェア 設定・ログ**（`p43`） | 512 MiB *（調整可）* | 512 MiB *（調整可）* | 純正ファームウェアの設定や診断ログ |
| **OpenWrt カーネル**（`p44`） | 推奨 64 MiB *（調整可）* | 推奨 64 MiB *（調整可）* | カーネルと DTB をまとめた FIT |
| **OpenWrt システム**（`p45`） | 512 MiB | 約 2.4 GiB | OpenWrt 本体・パッケージ・設定 |
| **OpenWrt ユーザー領域**（`p46`） | 約 1.9 GiB（ext4） | なし | `sysupgrade` でも消えない独立保存領域 |

「パーティション容量を調整（任意）」を開くと、選択した FIT イメージの実サイズ・最小容量・推奨容量（`max(64 MiB, FIT サイズの 1.5 倍)`、4 MiB 単位切り上げ）を確認・変更できます。  
導入後の通常の `sysupgrade` ではパーティションサイズは変更されないため、更新時はカーネルとルートファイルシステムが既存領域に収まることを確認してください。

---

## 復旧・メンテナンス

ホーム画面の **復旧・メンテナンス**（手順は **準備 → 接続** で共通）から、次の操作ができます：

- **OpenWrt を再インストール**  
  OpenWrt を初期化して入れ直します（純正ファームウェアと OpenWrt ユーザー領域 `p46` は残ります）。
- **OpenWrt ユーザー領域をフォーマット**  
  4 分割環境で `p46` の中身だけを消去・再フォーマットします。
- **純正ファームウェアへ復元**  
  OpenWrt を削除し、保存済みバックアップから純正ファームウェアへ戻します。
- **起動スロット切替**  
  次回起動するスロットを **Slot A / Slot B** で切り替えます。
- **純正ファームウェアの自動更新**  
  Slot A・B の純正ファームウェア自動更新をブロック／許可します。

---

## 起動の仕組みとこの方式の限界

### 未署名の OpenWrt を起動する仕組み

1. **署名済み Slot B を起動**  
   純正ブートローダー（LK）が通常どおり署名済みの純正 Slot B カーネルを起動します。
2. **FIT を読み込み `kexec` で切り替え**  
   Slot B の書き込み可能領域にある起動フックと C 製ローダーが `p44`（`openwrt_kernel`）からカーネルと DTB を読み込み、形式と領域境界を確認したうえで `kexec` により OpenWrt を起動します。
   OpenWrt は `p45`（`openwrt_rootfs`）をルートファイルシステムとしてマウントします。
3. **起動失敗時の自動フォールバック**  
   プリローダーは温間再起動時に Slot B の起動試行回数を記録しており、OpenWrt が正常に起動完了するとそのリトライ回数だけを `0` に戻します。
   failsafe からの温間再起動でリトライ回数が 2 になっても OpenWrt に戻れます。3 以上の場合、ローダーは `kexec` をスキップして純正 Slot B をそのまま起動します。

ファイル配置、手動導入、ビルド手順については [BUILDING.md](BUILDING.md) を参照してください。

### この方式の限界・トレードオフ

- **起動時間がやや長い（約 60〜65 秒）**  
  純正ファームウェアのカーネルを経由してから `kexec` で OpenWrt を起動する 2 段階起動のため。
- **約 15.4 MiB の RAM を解放できない**  
  電源投入直後のコールドブートではなく `kexec` 経由で引き継ぐため、ブートローダーや純正ファームウェアが初期化した DMA / MDMA 用の予約メモリ（2 GiB 中 約 15.4 MiB）は安全のため隔離・保持されます。
- **ストレージの一部は純正ファームウェア用に残る**  
  純正ブートローダー・Slot A/B の純正ファームウェア・純正ファームウェア設定・ログ領域を保護するため、OpenWrt に使えるのは `user_data` を縮小して確保した約 2.5 GiB です。
- **純正ファームウェアの自動更新（OTA）対策が必要**  
  純正ファームウェア（Slot B）が自動更新されるとローダーが上書きされる可能性があるため、導入時に自動更新をブロックする設定を推奨しています。

---

## コマンドラインでの使い方（上級者向け）

ブラウザを自動で開かずに起動したり、ポート番号を固定したりする場合は次のように実行します：

```sh
python3 installer/air6-web-ui.py --no-browser --port 8766
```

CLI 版（`installer/air6-install.py`）は UART 操作や電源入れ直しを自動で行いません。  
ご自身で純正ファームウェアの early shell と直結 LAN（任意の同一サブネット。下の `<HOST_IP>` をホスト側 IP に置き換えてください。例：`192.168.3.250`）を準備し、各コマンドが出力する `Bootstrap:` 行をルーター側のシェルへ貼り付けてください。

### early shell の入り方（UART、115200 8N1）

1. ルーターの電源を入れ、`app gem_boot` が表示されたら **`Ctrl+C`** を押して LK プロンプト（`] `）で止めます。
2. early shell を起動します：
   ```sh
   kcmdline append init=/bin/sh
   repeat 1 60000 help
   ```
3. `# ` プロンプトが出たら、`<HOST_IP>` と同じサブネットで `eth0` を有効にします（`192.168.3.0/24` の例）：
   ```sh
   swconfig dev switch0 port 1 set link 'autoneg on'
   swconfig dev switch0 port 2 set link 'autoneg on'
   ip link set eth0 up
   ip addr add 192.168.3.1/24 dev eth0
   ```

### 初回インストール

```sh
# 1. 端末の状態を確認
python3 installer/air6-install.py device-inspect \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 2. バックアップ、更新防止、導入、Slot B 選択
python3 installer/air6-install.py device-setup ./air6-stock-backup --prevent-updates \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256
```

*（3 分割にする場合は `--p43-sectors 1048576` を指定し `--p45-sectors` を省略します。容量は 512 バイトセクター単位・8 の倍数で指定します。）*

### 保守コマンド

書き込み範囲を確認してから YES と入力します。`--plan` は PC 側の事前確認のみです。ローダーを戻す場合、確認と更新の両方で `--restore-kit ./saved-loader/kit.tar` を指定し、新しい退避先を選んでください。更新で使う 2 つのハッシュは直前の確認結果から転記します。

```sh
python3 installer/air6-install.py device-verify ./air6-stock-backup --json
python3 installer/air6-install.py device-loader-update --dry-run \
    --listen <HOST_IP> --runtime installer-runtime/bin
python3 installer/air6-install.py device-loader-update --backup ./saved-loader \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --current-sha256 CURRENT_SHA256 --target-sha256 TARGET_SHA256

# OpenWrt をクリーン再インストール（純正ファームウェアと p46 は保持）
python3 installer/air6-install.py device-reflash \
    --listen <HOST_IP> --runtime installer-runtime/bin \
    --sysupgrade sysupgrade.bin --sha256 EXPECTED_SHA256

# OpenWrt ユーザー領域（p46）だけをフォーマット
python3 installer/air6-install.py device-format-data \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 次回起動スロットを切替（a または b）
python3 installer/air6-install.py device-boot-slot --slot a \
    --listen <HOST_IP> --runtime installer-runtime/bin

# 純正ファームウェアの自動更新を確認・変更（status / disable / enable）
python3 installer/air6-install.py device-fota --mode status \
    --listen <HOST_IP> --runtime installer-runtime/bin

# バックアップから純正ファームウェアへ復元
python3 installer/air6-install.py device-rollback ./air6-stock-backup \
    --listen <HOST_IP> --runtime installer-runtime/bin
```

純正復元は導入前に作成した形式 1 のバックアップ専用です。OpenWrt と p46 のデータは消去されます。現在の NV は維持し、Slot B の書き込み領域、p43、GPT と導入前の自動更新設定を戻します。導入後のバックアップは p44〜46 を含みません。

クリーン再インストールではカーネルとルートファイルシステムの更新前にローダーを照合し、導入済みのローダー、起動優先度と両側の retry を保持します。B の選択や retry のリセットには別操作の `device-boot-slot --slot b` を使います。retry は未完了の起動回数で、正常値は 0 です。温間再起動で 3 に達すると純正 B に戻る可能性があり、4 に達するとスロット切替の危険があります。再起動前に温間・冷間の予測を確認してください。

`--plan` は PC 内の確認です。書込み操作に `--live-plan` を付けると、接続して書込み前の計画を確認できます。実行時に同じ入力と `--plan-digest` でその計画の `plan_digest` を指定すると、計画が変わった場合に停止します。`device-image-write --target openwrt` はこの値と、純正 A から復旧できることを示す `--recovery-slot a` が必須です。信頼できる sysupgrade イメージと照合値を使用してください。署名検証は行いません。

### 開発版の復旧操作

CLI とローカル Web API は同じ agent を使用します。実機試験は未実施です。現行画面から利用できる操作は API の一部です。この端末の信頼できるバックアップと、正常に起動できる純正の復旧経路を確保してください。

- `device-selective-restore` には `--backup DIR`、`--target`、`--recovery-slot` を指定します。正常で優先起動に設定された純正 Early Shell を使います。A からは `slot-b`（p39 → p38）、B からは `slot-a`（p26 → p25）を復元できます。対応するもう一方の内容が一致するときは単体指定も可能です。p39 全体を戻すとローダーと設定も置き換わります。p43 は位置と容量が同じ場合に限ります。
- 純正の `device-image-write` には同じ指定と、対象ごとに `--part PART FILE SHA256` が必要です。同一端末のバックアップで端末と復旧先を確認します。書き込むファイルはバックアップと異なっても構いません。入力ファイルごとに信頼できる SHA-256 を指定してください。boot は Android v2 形式で、末尾の空き領域をゼロで埋めます。rootfs は保存時と同じ SquashFS と ext4 の境界を持つ全領域の非圧縮イメージを使います。署名や起動可否は検証しません。ファームウェアの組み合わせは事前に確認してください。p43 は選択復元専用です。
- A からの `device-reflash`、OpenWrt ペア書込み、`device-loader-update` には対応する B で取得した `--recovery-backup DIR` が必要です。B の boot と rootfs の読み取り専用部分を照合します。ローダー更新は既知の導入版に限り、現行版の退避先には別の新規ディレクトリを使います。
- これらの書込みにはライブ計画のダイジェストと明示確認が必要です。起動設定は保持します。切替前には両スロットの状態を確認してください。

終了コード 6 は書込みが始まった可能性を示します。電源とバックアップを保ち、再試行せずに起動制御と領域構成を再確認してください。今回の形式では expdb の配置情報のみを残します。旧開発版のバックアップには取得時のインストーラーを保管してください。
オフラインのディスクイメージ操作を含む全オプションは `python3 installer/air6-install.py --help` を参照してください。

---

## 動作確認状況と制限事項

- **v1.0.1 での実機確認（1台）**　既存環境でローダーを更新し、対応する OpenWrt を設定引き継ぎで導入しました。自動起動、起動成功の通知を一度止めた後の純正 Slot B への自動復帰、電源再投入後の OpenWrt 起動を確認しました。
- **旧版での実機確認**（Air ターミナル 6、Slot B `1.01.46` / Slot A `1.01.52`）
  - **macOS ホスト**: 自動 UART 接続、4 分割・3 分割インストール、無人コールドブート、ソフトウェア再起動、標準 `sysupgrade`（設定保持・リセット両方、`p46` 保持）、クリーン再インストール、ユーザー領域フォーマット、Slot A/B 切替、純正ファームウェア自動更新ブロック／許可、バックアップからの純正ファームウェア完全復元、および起動未完了時の Slot B 自動フォールバック。
  - **Windows 11 ホスト**: `Start Installer (Windows).bat` 起動、Web GUI、COM ポート自動検出（Silicon Labs CP210x ドライバ使用）、自動 UART early shell 接続、直結 LAN 通信、および Slot A/B 切替。
- **実機未確認**
  - 今回の初回導入、gzip バックアップ、純正復元、自動更新設定とローダー単独更新はオフライン試験のみです。
  - Linux ホスト環境（ARM64 VM 内でのみ検証済み）。
  - Windows 11 での初回インストール／純正復元のフル通し実行。
  - 他の Air ターミナル 6 ハードウェアリビジョンや他の純正ファームウェアバージョン。
