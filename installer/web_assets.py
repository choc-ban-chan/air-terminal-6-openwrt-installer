# SPDX-License-Identifier: GPL-2.0-only
"""Self-contained bilingual HTML/CSS/browser JavaScript; no remote assets."""
import html
import json

TEXT = {
'en': {
 'title': 'Air Terminal 6',
 'subtitle': 'OpenWrt Installer',
 'home_title': 'Select an action',
 'install_tab': 'Install OpenWrt',
 'recovery_tab': 'Recovery & Maintenance',
 'home_install_desc': 'First-time OpenWrt setup.',
 'home_recovery_desc': 'Reinstall OpenWrt, restore stock firmware, or change settings.',
 'home_back': 'Home',
 'step_prepare': 'Prepare',
 'step_connect': 'Connect',
 'step_image': 'Image',
 'step_layout': 'Storage',
 'step_backup_opt': 'Backup',
 'step_run': 'Install',
 'step_done': 'Done',
 'next_btn': 'Next',
 'rec_step_choose': 'Choose Action',
 'rec_step_run': 'Run',
 'prep_title': 'Prepare connection',
 'prep_uart': '1. Connect your USB-UART adapter between the router\'s bottom micro-USB port and your PC.',
 'prep_lan': '2. Connect an Ethernet cable directly between the router\'s LAN1 port and your PC.',
 'prep_ip': '3. Set a static IPv4 address on your PC Ethernet:',
 'mac_guide': 'macOS: System Settings → Network → Ethernet → Details → TCP/IP',
 'win_guide': 'Windows: Settings → Network & internet → Ethernet → IP assignment → Manual (IPv4)',
 'linux_guide': 'Linux: Settings → Network → Wired → IPv4 → Manual',
 'mac_fields': 'Configure IPv4: Manually\nIP address: 192.168.3.250\nSubnet mask: 255.255.255.0\nRouter: (leave blank)',
 'win_fields': 'IP address: 192.168.3.250\nSubnet mask: 255.255.255.0\nGateway: (leave blank)',
 'linux_fields': 'Address: 192.168.3.250\nNetmask: 255.255.255.0\nGateway: (leave blank)',
 'connection': 'Connection settings',
 'connection_help': 'Confirm the detected UART port and PC Ethernet IP, then connect.',
 'serial': 'UART port',
 'serial_none': 'No USB-UART detected',
 'serial_manual': 'Enter manually...',
 'refresh_ports': 'Refresh',
 'address': 'PC Ethernet IP',
 'manual': 'Enter manually...',
 'os_doc': 'Official OS guide',
 'connect_btn': 'Connect',
 'connecting': 'Restart your router',
 'connecting_hint': 'Unplug and replug the router\'s power cable. This will continue automatically once detected.',
 'booting_title': 'Starting maintenance mode...',
 'booting_hint': 'This usually takes about 90 seconds. Do not turn off the router.',
 'elapsed_unit': 's',
 'cancel': 'Cancel',
 'back': 'Back',
 'already_installed': 'OpenWrt is already installed on this router. Use Recovery & Maintenance instead.',
 'go_recovery': 'Open Recovery & Maintenance',
 'image_section': 'OpenWrt Image',
 'drop': 'Drop sysupgrade.bin here, or click to select',
 'choose_file': 'Select file',
 'computed': 'Selected file SHA-256',
 'trusted': 'Compare with release SHA-256 (optional)',
 'trusted_placeholder': 'Paste release SHA-256 (optional)',
 'hash_wait': 'Shown after selecting a file',
 'hash_match': 'Verified',
 'hash_mismatch': 'SHA-256 does not match.',
 'layout_section': 'Storage Layout',
 'fit_payload': 'FIT image size',
 'fit_minimum': 'Minimum kernel size',
 'fit_recommended': 'Recommended kernel size',
 'fit_capacity': 'OpenWrt kernel size (MiB)',
 'fit_capacity_help': 'Defaults to the recommended size with room for future updates.',
 'fit_choose': 'Choose a supported OpenWrt FIT image first.',
 'fit_too_small': 'Increase OpenWrt kernel size to at least',
 'fit_too_large': 'Maximum OpenWrt kernel size for this layout:',
 'fit_alignment': 'Enter OpenWrt kernel size in 4 KiB increments.',
 'four': 'Separate OpenWrt user storage (4 partitions)',
 'four_desc': 'OpenWrt system: 512 MiB. Remaining space is separate user storage.',
 'three': 'Single OpenWrt system partition (3 partitions)',
 'three_desc': 'The OpenWrt system uses the remaining space after the stock firmware data and kernel partitions.',
 'customize_size': 'Adjust partition sizes (optional)',
 'stock_size': 'Stock firmware data & logs (user_data) size (MiB)',
 'before': 'Current',
 'after': 'After install',
 'protected': 'Stock firmware (protected)',
 'stock_data': 'Stock firmware data & logs',
 'boot': 'OpenWrt kernel',
 'openwrt': 'OpenWrt system',
 'data': 'OpenWrt user storage',
 'usage': 'Stock firmware data & logs used',
 'minimum': 'Minimum',
 'usage_warn': 'Stock firmware data & logs exceed 512 MiB. Increase the size below.',
 'size_bad': 'Selected size does not fit.',
 'options_section': 'Stock Firmware Protection',
 'backup_section': 'Backup',
 'prevent': 'Block automatic stock firmware updates (Recommended)',
 'backup': 'Backup folder',
 'backup_placeholder': 'Choose a folder...',
 'skip_backup': 'Skip stock firmware backup (not recommended)',
 'skip_backup_warn': 'Without a backup, you cannot restore stock firmware later. Only skip if you already have a verified stock firmware backup.',
 'browse': 'Choose...',
 'start_install': 'Install OpenWrt',
 'installing_title': 'Installing OpenWrt',
 'running_title': 'Working...',
 'do_not_turn_off': 'Do not turn off the router.',
 'step_fota': 'Block stock firmware auto-updates',
 'step_backup': 'Back up stock firmware',
 'step_install': 'Install OpenWrt',
 'step_slot': 'Prepare boot slot',
 'done_title': 'Installation complete',
 'done_sub': 'Unplug the USB-UART cable, restart the router, and set your PC Ethernet back to DHCP (Automatic). After about 1 minute, open http://192.168.1.1',
 'rec_done_title': 'Done',
 'rec_done_sub': 'You can now unplug the USB cable and restart the router, or go back for another task.',
 'back_to_actions': 'Back to actions',
 'return_home': 'Return to Home',
 'paste_cmd': 'Paste this command into your UART terminal:',
 'copy': 'Copy',
 'copied': 'Copied',
 'device_status': 'Device status',
 'stock_badge': 'Stock firmware',
 'installed_badge': 'OpenWrt Installed',
 'priority': 'Boot slot',
 'fota_status': 'Stock auto-updates',
 'on': 'Blocked',
 'off': 'Allowed',
 'unknown': 'Unknown',
 'rec_group_storage': 'Firmware & Storage (Writes / Erases)',
 'rec_group_boot': 'Boot',
 'rec_group_stock': 'Stock Firmware Protection',
 'reflash': 'Reinstall OpenWrt',
 'reflash_desc': 'Requires the matching loader in Slot B. Reinstall resets OpenWrt settings and keeps stock firmware and user storage.',
 'rollback': 'Restore Stock Firmware',
 'rollback_desc': 'Remove OpenWrt and restore your stock firmware backup.',
 'slot': 'Switch Boot Slot',
 'slot_desc': 'Choose Slot A or Slot B for the next boot.',
 'slot_a': 'Use Slot A',
 'slot_b': 'Use Slot B',
 'format': 'Format User Storage',
 'format_desc': 'Erase all files in OpenWrt user storage.',
 'format_disabled': 'Available only on a 4-partition OpenWrt installation.',
 'fota_title': 'Stock Firmware Auto-Updates',
 'fota_desc': 'Block or allow automatic stock firmware updates.',
 'disable_fota': 'Block updates',
 'enable_fota': 'Allow updates',
 'original_backup': 'Stock backup folder',
 'confirm_title': 'Confirm',
 'confirm_check': 'I understand and want to proceed.',
 'confirm_setup': 'Back up stock firmware, install OpenWrt with the selected layout, and prepare Slot B.',
 'confirm_setup_skip': 'Install OpenWrt and prepare Slot B without making a stock firmware backup. A verified existing backup is required for stock restoration.',
 'confirm_reflash': 'Reinstall OpenWrt and erase its settings. Stock firmware and user storage are kept.',
 'confirm_format-data': 'Erase all files in OpenWrt user storage.',
 'confirm_rollback': 'Remove OpenWrt and restore stock firmware from the selected backup. (If stock firmware auto-updates were changed after backup, Slot A is verified by its firmware SquashFS and other files instead of a full-partition hash.)',
 'confirm_boot-slot': 'Switch the next preferred boot slot.',
 'confirm_fota_disable': 'Block automatic updates on stock firmware (Slot A & B). Note: If you already have a stock firmware backup, Slot A\'s full-partition hash will differ from that backup (firmware SquashFS integrity is still checked on restore).',
 'confirm_fota_enable': 'Allow automatic updates on stock firmware (Slot A & B). Note: If you already have a stock firmware backup, Slot A\'s full-partition hash will differ from that backup (firmware SquashFS integrity is still checked on restore).',
 'run_setup': 'Install OpenWrt',
 'run_reflash': 'Reinstall OpenWrt',
 'run_format-data': 'Format User Storage',
 'run_rollback': 'Restore Stock Firmware',
 'run_slot_a': 'Use Slot A',
 'run_slot_b': 'Use Slot B',
 'run_fota_disable': 'Block updates',
 'run_fota_enable': 'Allow updates',
 'folder_title': 'Choose folder',
 'folder_help_new': 'A new dated backup folder will be created inside.',
 'folder_help_existing': 'Select your existing stock firmware backup folder.',
 'home_root': 'Home',
 'files_root': 'Files',
 'up': 'Up',
 'select_folder': 'Select',
 'folder_error': 'Cannot open this folder.',
 'connect_error': 'Cannot reach local tool. Keep the terminal window open.',
 'reconnecting': 'Connection interrupted. Reconnecting to the current operation. Keep the terminal open and do not turn off the router.',
 'auth_error': 'Open the URL shown in the terminal window.',
},
'ja': {
 'title': 'Air Terminal 6',
 'subtitle': 'OpenWrt インストーラー',
 'home_title': '操作を選択',
 'install_tab': '初回インストール',
 'recovery_tab': '復旧・メンテナンス',
 'home_install_desc': 'OpenWrt の初回セットアップを行います。',
 'home_recovery_desc': '再インストール・純正ファームウェアへの復元・設定変更',
 'home_back': 'ホーム',
 'step_prepare': '準備',
 'step_connect': '接続',
 'step_image': 'イメージ',
 'step_layout': '構成',
 'step_backup_opt': 'バックアップ',
 'step_run': '実行',
 'step_done': '完了',
 'next_btn': '次へ',
 'rec_step_choose': '操作を選ぶ',
 'rec_step_run': '実行',
 'prep_title': '接続の準備',
 'prep_uart': '1. USB-UART 変換アダプターで、ルーター底面の micro-USB ポートと PC を接続します。',
 'prep_lan': '2. ルーターの LAN1 ポートと PC を LAN ケーブルで直接つなぎます。',
 'prep_ip': '3. PC の有線 LAN を固定 IP に設定します：',
 'mac_guide': 'macOS：システム設定 → ネットワーク → Ethernet → 詳細 → TCP/IP',
 'win_guide': 'Windows：設定 → ネットワークとインターネット → イーサネット → IP 割り当て → 手動（IPv4）',
 'linux_guide': 'Linux：設定 → ネットワーク → 有線 → IPv4 → 手動',
 'mac_fields': 'IPv4 の構成：手動\nIP アドレス：192.168.3.250\nサブネットマスク：255.255.255.0\nルーター：空欄',
 'win_fields': 'IP アドレス：192.168.3.250\nサブネットマスク：255.255.255.0\nゲートウェイ：空欄',
 'linux_fields': 'IP アドレス：192.168.3.250\nネットマスク：255.255.255.0\nゲートウェイ：空欄',
 'connection': '接続設定',
 'connection_help': '検出された UART ポートと PC の有線 LAN IP を確認して接続してください。',
 'serial': 'UART ポート',
 'serial_none': 'USB-UART が見つかりません',
 'serial_manual': '手入力...',
 'refresh_ports': '再検出',
 'address': 'PC の有線 LAN IP',
 'manual': '手入力...',
 'os_doc': 'OS の公式ガイド',
 'connect_btn': '接続する',
 'connecting': '端末を再起動してください',
 'connecting_hint': '電源ケーブルを一度抜いて差し直してください。起動を検出すると自動で進みます。',
 'booting_title': 'メンテナンスモードで起動中...',
 'booting_hint': '起動まで約 90 秒かかります。電源を切らずにお待ちください。',
 'elapsed_unit': ' 秒',
 'cancel': 'キャンセル',
 'back': '戻る',
 'already_installed': 'この端末にはすでに OpenWrt が入っています。「復旧・メンテナンス」をご利用ください。',
 'go_recovery': '復旧・メンテナンスへ',
 'image_section': 'OpenWrt イメージ',
 'drop': 'sysupgrade.bin をドロップ、またはクリックして選択',
 'choose_file': 'ファイルを選択',
 'computed': '選択ファイルの SHA-256',
 'trusted': '配布元の SHA-256 と照合（任意）',
 'trusted_placeholder': 'リリースページの SHA-256 を貼り付け（任意）',
 'hash_wait': 'ファイルを選択すると表示されます',
 'hash_match': '一致しました',
 'hash_mismatch': 'SHA-256 が一致しません。',
 'layout_section': 'ストレージ構成',
 'fit_payload': 'FIT イメージサイズ',
 'fit_minimum': 'OpenWrt カーネルの最小容量',
 'fit_recommended': 'OpenWrt カーネルの推奨容量',
 'fit_capacity': 'OpenWrt カーネルの容量（MiB）',
 'fit_capacity_help': '将来の更新に備えた推奨容量が初期設定されています。必要に応じて変更できます。',
 'fit_choose': '対応する OpenWrt FIT イメージを先に選択してください。',
 'fit_too_small': 'OpenWrt カーネルの容量を次の最小値以上にしてください：',
 'fit_too_large': 'この構成で使用できる OpenWrt カーネルの上限：',
 'fit_alignment': 'OpenWrt カーネルの容量は 4 KiB 単位で指定してください。',
 'four': 'OpenWrt ユーザー領域を分ける（4 分割）',
 'four_desc': 'OpenWrt システムは 512 MiB。残りを独立したユーザー領域にします。',
 'three': 'OpenWrt システムを広く使う（3 分割）',
 'three_desc': '純正ファームウェア 設定・ログと OpenWrt カーネルを除いた残りを、OpenWrt システムに使います。',
 'customize_size': 'パーティション容量を調整（任意）',
 'stock_size': '純正ファームウェア 設定・ログ user_data（MiB）',
 'before': '現在',
 'after': 'インストール後',
 'protected': '純正ファームウェア（保護）',
 'stock_data': '純正ファームウェア 設定・ログ',
 'boot': 'OpenWrt カーネル',
 'openwrt': 'OpenWrt システム',
 'data': 'OpenWrt ユーザー領域',
 'usage': '純正ファームウェア 設定・ログの使用量',
 'minimum': '最小目安',
 'usage_warn': '512 MiB を超えています。下の純正ファームウェア 設定・ログの容量を増やしてください。',
 'size_bad': '選択した容量が収まりません。',
 'options_section': '純正ファームウェア の保護',
 'backup_section': 'バックアップ',
 'prevent': '純正ファームウェア の自動更新を防止する（推奨）',
 'backup': 'バックアップ保存先',
 'backup_placeholder': '保存先フォルダーを選択してください',
 'skip_backup': '純正ファームウェア のバックアップをスキップする（非推奨）',
 'skip_backup_warn': 'バックアップなしでは後から純正ファームウェアへ復元できなくなります。すでに別の純正ファームウェアバックアップをお持ちの場合のみ選択してください。',
 'browse': '選択...',
 'start_install': 'インストールを開始',
 'installing_title': 'OpenWrt をインストール中',
 'running_title': '処理を実行中...',
 'do_not_turn_off': '電源を切らずにお待ちください。',
 'step_fota': '純正ファームウェアの自動更新防止',
 'step_backup': '純正ファームウェアをバックアップ',
 'step_install': 'OpenWrt をインストール',
 'step_slot': '起動スロットを準備',
 'done_title': 'インストール完了',
 'done_sub': 'USB-UART ケーブルを外して電源を入れ直し、PC の有線 LAN を DHCP（自動）に戻してください。約 1 分後に http://192.168.1.1 を開けます。',
 'rec_done_title': '完了しました',
 'rec_done_sub': 'USB ケーブルを外してルーターの電源を入れ直すか、戻って別の操作を行えます。',
 'back_to_actions': '操作一覧へ戻る',
 'return_home': 'ホームへ戻る',
 'paste_cmd': 'このコマンドを UART ターミナルへ貼り付けてください：',
 'copy': 'コピー',
 'copied': 'コピー済み',
 'device_status': '現在の状態',
 'stock_badge': '純正ファームウェア',
 'installed_badge': 'OpenWrt 導入済み',
 'priority': '起動スロット',
 'fota_status': '純正ファームウェア 自動更新',
 'on': 'ブロック中',
 'off': '許可',
 'unknown': '不明',
 'rec_group_storage': 'OS・ストレージ操作（書き込み・消去）',
 'rec_group_boot': '起動設定',
 'rec_group_stock': '純正ファームウェア の保護設定',
 'reflash': 'OpenWrt を再インストール',
 'reflash_desc': 'Slot B に同じローダーが必要です。OpenWrt の設定は初期化され、純正ファームウェアとユーザー領域は残ります。',
 'rollback': '純正ファームウェアへ復元',
 'rollback_desc': 'OpenWrt を削除し、バックアップから純正ファームウェアへ戻します。',
 'slot': '起動スロット切替',
 'slot_desc': '次回起動するスロット（A / B）を切り替えます。',
 'slot_a': 'Slot A にする',
 'slot_b': 'Slot B にする',
 'format': 'OpenWrt ユーザー領域をフォーマット',
 'format_desc': 'OpenWrt ユーザー領域のファイルをすべて消去します。',
 'format_disabled': '4 分割の OpenWrt 導入済み端末でのみ使えます。',
 'fota_title': '純正ファームウェア の自動更新',
 'fota_desc': '純正ファームウェア の自動更新をブロック／許可します。',
 'disable_fota': '自動更新をブロック',
 'enable_fota': '自動更新を許可',
 'original_backup': '純正ファームウェアバックアップ',
 'confirm_title': '実行の確認',
 'confirm_check': '内容を確認しました。続行します。',
 'confirm_setup': '純正ファームウェアをバックアップし、選択した構成で OpenWrt をインストールします。',
 'confirm_setup_skip': '純正ファームウェアをバックアップせず、OpenWrt を導入してスロット B の起動を準備します。純正への復元には、保管済みの検証済みバックアップが必要です。',
 'confirm_reflash': 'OpenWrt を初期化して再インストールします。純正ファームウェアとユーザー領域は保持します。',
 'confirm_format-data': 'OpenWrt ユーザー領域のファイルをすべて消去します。',
 'confirm_rollback': 'OpenWrt を削除し、選んだバックアップから純正ファームウェアへ復元します。（バックアップ後に自動更新設定を変更していた場合、Slot A は全体ハッシュではなく OS 本体と他ファイルの整合性で検証します。）',
 'confirm_boot-slot': '次回の起動スロットを切り替えます。',
 'confirm_fota_disable': '純正ファームウェア（Slot A・B）の自動更新をブロックします。※すでに純正ファームウェアバックアップがある場合、Slot A 全体のハッシュはバックアップと一致しなくなります（復元時は OS 本体の整合性で検証します）。',
 'confirm_fota_enable': '純正ファームウェア（Slot A・B）の自動更新を許可します。※すでに純正ファームウェアバックアップがある場合、Slot A 全体のハッシュはバックアップと一致しなくなります（復元時は OS 本体の整合性で検証します）。',
 'run_setup': 'インストールを開始',
 'run_reflash': '再インストール',
 'run_format-data': 'ユーザー領域をフォーマット',
 'run_rollback': '純正ファームウェアへ復元',
 'run_slot_a': 'Slot A にする',
 'run_slot_b': 'Slot B にする',
 'run_fota_disable': '防止をオンにする',
 'run_fota_enable': '防止をオフにする',
 'folder_title': 'フォルダーを選択',
 'folder_help_new': '選んだ場所の中に新しいバックアップを作成します。',
 'folder_help_existing': '保存済みの純正ファームウェアバックアップフォルダーを選択してください。',
 'home_root': 'ホーム',
 'files_root': 'ファイル',
 'up': '上へ',
 'select_folder': '選択',
 'folder_error': 'このフォルダーを開けません。',
 'connect_error': 'ローカルツールに接続できません。ターミナルを開いたままにしてください。',
 'reconnecting': '通信が途切れました。実行中の処理に再接続しています。ターミナルを開いたまま、端末の電源を切らずにお待ちください。',
 'auth_error': 'ターミナルに表示された URL を開いてください。',
}}

STYLE = r'''
:root{
  color-scheme:light;
  --bg:#f2f7fa;--surface:#ffffff;--ink:#002b49;--muted:#4b6578;--line:#d6e2ea;
  --accent:#002b49;--accent-hover:#00406b;--cyan:#00b5e2;--wash:#e6f7fc;--danger:#dc2626;--danger-bg:#fef2f2;
  --warn:#92400e;--warn-bg:#fffbeb;--radius:16px;
  font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI","Hiragino Sans","Noto Sans JP",sans-serif;
  font-size:15px;
}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:radial-gradient(circle at top,#e6f7fc 0%,#f3f8fb 48%,#edf3f7 100%);color:var(--ink);line-height:1.6}
[hidden]{display:none!important}
h1,h2,h3,p{margin:0}
button,input,select,textarea{font:inherit}
button{cursor:pointer;border:1px solid var(--line);border-radius:10px;background:#fff;color:var(--ink);padding:10px 16px;font-weight:600;min-height:42px;transition:background .15s,border-color .15s,transform .1s,box-shadow .15s}
button:hover:not(:disabled){background:#f8fafc;border-color:#cbd5e1}
button:active:not(:disabled){transform:translateY(1px)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff;box-shadow:0 2px 8px rgba(13,122,112,.22)}
button.primary:hover:not(:disabled){background:var(--accent-hover);border-color:var(--accent-hover)}
button.danger{color:var(--danger);border-color:#fecaca;background:#fff}
button.danger:hover:not(:disabled){background:var(--danger-bg)}
button.danger.solid{background:var(--danger);border-color:var(--danger);color:#fff}
button.ghost{border-color:transparent;background:transparent;color:var(--muted);padding:8px 10px}
button.ghost:hover:not(:disabled){background:#e9eff1;color:var(--ink)}
button:disabled{opacity:.45;cursor:not-allowed;box-shadow:none}
button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #38bdf8;outline-offset:2px}
input:not([type=checkbox]):not([type=radio]):not([type=file]),select,textarea{
  width:100%;height:44px;border:1px solid #cbd5e1;border-radius:10px;background:#fff;color:var(--ink);padding:0 12px;
}
textarea{height:auto;padding:10px 12px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.8rem}
a{color:var(--accent);text-underline-offset:3px}

.shell{max-width:740px;margin:0 auto;padding:28px 20px 64px}
.top{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:28px}
.brand{display:flex;align-items:center;gap:12px;cursor:pointer;user-select:none}
.brand-icon{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,#0d7a70,#14b8a6);color:#fff;display:grid;place-items:center;box-shadow:0 4px 14px rgba(13,122,112,.25);flex-shrink:0}
.brand h1{font-size:1.25rem;font-weight:750;letter-spacing:-.02em;line-height:1.2}
.brand p{font-size:.82rem;color:var(--muted)}
.top-right{display:flex;align-items:center;gap:10px}
.icon-btn{width:36px;height:36px;min-height:36px;padding:0;border-radius:10px;display:grid;place-items:center;color:var(--muted);font-weight:700;font-size:.95rem}
.icon-btn:hover:not(:disabled){color:var(--ink)}
.lang-switch{display:inline-flex;background:#e2e8f0;padding:3px;border-radius:10px;gap:2px}
.lang-switch button{min-height:32px;padding:4px 12px;border:0;border-radius:8px;background:transparent;color:#475569;font-size:.82rem;font-weight:650}
.lang-switch button[aria-pressed=true]{background:#fff;color:var(--ink);box-shadow:0 1px 4px rgba(15,23,42,.12)}

.alert{margin-bottom:18px;padding:14px 16px;border-radius:12px;background:var(--danger-bg);color:#991b1b;border:1px solid #fecaca;font-size:.9rem}
.notice{margin-top:12px;padding:12px 14px;border-radius:10px;background:var(--warn-bg);color:var(--warn);border:1px solid #fde68a;font-size:.88rem}

.home-wrap{padding:24px 0 8px}
.home-wrap h2{text-align:center;font-size:1.5rem;font-weight:750;letter-spacing:-.02em;margin-bottom:24px}
.home-grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.home-card{text-align:left;padding:28px 24px;border-radius:18px;background:#fff;border:1.5px solid var(--line);box-shadow:0 4px 20px rgba(15,23,42,.05);display:flex;flex-direction:column;gap:12px;min-height:168px}
.home-card:hover{transform:translateY(-3px);border-color:var(--accent);box-shadow:0 12px 28px rgba(13,122,112,.12);background:#fff}
.hc-icon{width:44px;height:44px;border-radius:12px;background:var(--wash);color:var(--accent);display:grid;place-items:center}
.home-card.rec .hc-icon{background:#fef3c7;color:#b45309}
.home-card strong{font-size:1.12rem;font-weight:720;color:var(--ink)}
.home-card span{font-size:.9rem;color:var(--muted);font-weight:400;line-height:1.5}

.flow-nav{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px;flex-wrap:wrap}
.stepper{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.step-pill{display:inline-flex;align-items:center;gap:6px;font-size:.82rem;font-weight:600;color:var(--muted);padding:5px 10px;border-radius:999px;background:#e8eef0}
.step-pill.active{background:var(--accent);color:#fff}
.step-pill.done{background:var(--wash);color:#065f56}

.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:28px;box-shadow:0 4px 24px rgba(15,23,42,.05)}
.card h2{font-size:1.25rem;font-weight:730;letter-spacing:-.015em}
.sub{color:var(--muted);font-size:.92rem;margin-top:6px}
.section{margin-top:24px;padding-top:22px;border-top:1px solid var(--line)}
.section:first-of-type{margin-top:20px;padding-top:0;border-top:0}
.section h3{font-size:.96rem;font-weight:700;margin-bottom:12px;color:var(--ink)}

.stack-fields{display:grid;grid-template-columns:1fr;gap:16px;margin-top:18px}
.field{display:flex;flex-direction:column;gap:6px;min-width:0}
.field label{font-size:.84rem;font-weight:650;color:#334155}
.label-row{display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:24px}
.link-btn{border:0;background:transparent;color:var(--accent);font-size:.8rem;font-weight:600;padding:2px 6px;min-height:0;border-radius:6px}
.link-btn:hover:not(:disabled){background:var(--wash);border-color:transparent}
.inline{display:flex;gap:8px;align-items:center}
.inline>*:first-child{flex:1;min-width:0}
.inline>button{flex-shrink:0;height:44px;min-height:44px}
.hint{font-size:.82rem;color:var(--muted)}
.mt10{margin-top:10px}.mt12{margin-top:12px}.mt14{margin-top:14px}.mt16{margin-top:16px}.mt18{margin-top:18px}.mt24{margin-top:24px}.mb6{margin-bottom:6px}.left{text-align:left}.center-row{justify-content:center}

details.soft{margin-top:16px;padding-top:12px;border-top:1px solid #f1f5f9}
details.soft summary{cursor:pointer;font-size:.86rem;font-weight:600;color:var(--muted);list-style:none;display:inline-flex;align-items:center;gap:6px}
details.soft summary::-webkit-details-marker{display:none}
details.soft summary::before{content:"▸";font-size:.78rem;transition:transform .15s ease;display:inline-block}
details.soft[open] summary::before{transform:rotate(90deg)}
details.soft summary:hover{color:var(--ink)}
details.soft .inner{margin-top:12px;display:grid;gap:12px}

.drop{position:relative;border:1.5px dashed #94a3b8;border-radius:12px;padding:22px 18px;display:flex;align-items:center;gap:14px;background:#f8fafc;transition:border-color .15s,background .15s}
.drop.drag,.drop:hover{border-color:var(--accent);background:var(--wash)}
.drop input{position:absolute;inset:0;opacity:0;width:100%;height:100%;cursor:pointer}
.drop p{flex:1;font-size:.9rem;color:#334155}
.hash-row{display:flex;align-items:center;gap:10px;margin-top:10px;font-size:.82rem}
.hash-val{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;background:#f1f5f9;padding:8px 10px;border-radius:8px;word-break:break-all;flex:1;font-size:.76rem;color:#334155}
.badge{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:.8rem;font-weight:650;background:var(--wash);color:#002b49}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.err{background:var(--danger-bg);color:var(--danger)}

.card-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.prep-list{display:grid;gap:14px;margin-top:18px}
.prep-item{padding:14px 16px;border-radius:12px;background:#f7fbfe;border:1px solid var(--line)}
.prep-item p{font-size:.94rem;color:var(--ink)}
.prep-item .prep-sub{margin-top:6px;font-size:.86rem;color:var(--muted)}
.prep-item .prep-mono{margin-top:8px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.84rem;line-height:1.7;white-space:pre-line;color:var(--ink);background:#eaf5fb;padding:10px 12px;border-radius:8px}
.radio-cards{display:grid;gap:10px}
.rcard{display:flex;align-items:flex-start;gap:12px;padding:14px 16px;border:1.5px solid var(--line);border-radius:12px;cursor:pointer;transition:border-color .15s,background .15s}
.rcard:has(input:checked){border-color:var(--cyan);background:#f0fafe}
.rcard input{margin-top:4px;accent-color:var(--accent)}
.rcard strong{display:block;font-size:.94rem}
.rcard small{display:block;color:var(--muted);font-size:.82rem;margin-top:2px}

.diagram{margin-top:14px}
.diagram .dlabel{font-size:.78rem;font-weight:650;color:var(--muted);margin-bottom:5px}
.pbar{display:block;width:100%;height:24px;border-radius:7px;overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:8px;font-size:.76rem;color:var(--muted)}
.legend span{display:inline-flex;align-items:center;gap:5px}
.legend i{width:8px;height:8px;border-radius:2px;display:inline-block}
.fit-sizes{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px 20px;margin:20px 0 14px;font-size:.9rem}
.fit-sizes dt{color:var(--muted)}
.fit-sizes dd{margin:0;text-align:right;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.storage-protected{fill:#94a3b8;background:#94a3b8}
.storage-stock{fill:#e69f00;background:#e69f00}
.storage-boot{fill:#cc79a7;background:#cc79a7}
.storage-root{fill:#0072b2;background:#0072b2}
.storage-data{fill:#009e73;background:#009e73}
.hash-val.empty{color:var(--muted)}

.check-line{display:flex;align-items:center;gap:10px;font-weight:600;font-size:.94rem;cursor:pointer;padding:12px 14px;border-radius:10px;background:#f8fafc;border:1px solid var(--line)}
.check-line input{width:18px;height:18px;accent-color:var(--accent);margin:0}

.actions-bar{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:26px;padding-top:20px;border-top:1px solid var(--line)}
.actions-bar.right{justify-content:flex-end}

.center-state{text-align:center;padding:24px 8px}
.center-state .sub{color:var(--ink);font-weight:600;margin-top:8px}
.spinner{width:40px;height:40px;border:3.5px solid #e2e8f0;border-top-color:var(--accent);border-radius:50%;margin:0 auto 18px;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.done-icon{width:54px;height:54px;border-radius:50%;background:var(--wash);color:var(--accent);display:grid;place-items:center;margin:0 auto 16px}
.checklist{list-style:none;padding:0;margin:20px auto;max-width:360px;text-align:left;display:grid;gap:10px}
.checklist li{display:flex;align-items:center;gap:10px;padding:10px 14px;border-radius:10px;background:#f8fafc;border:1px solid var(--line);font-size:.92rem;font-weight:600;color:var(--muted)}
.checklist li.done{background:var(--wash);border-color:#8ce0f5;color:#002b49}
progress{width:100%;height:10px;border:0;border-radius:999px;accent-color:var(--accent);margin:14px 0 6px}
.log{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.75rem;white-space:pre-wrap;max-height:180px;overflow:auto;background:#0f172a;color:#e2e8f0;padding:12px;border-radius:10px;text-align:left}

.summary-strip{display:flex;flex-wrap:wrap;gap:10px 20px;align-items:center;padding:14px 16px;border-radius:12px;background:#f8fafc;border:1px solid var(--line);margin-top:14px;font-size:.88rem}
.summary-strip strong{color:var(--ink)}
.rec-group{margin-top:22px}
.rec-group-title{font-size:.78rem;font-weight:700;letter-spacing:.03em;text-transform:uppercase;color:var(--muted);margin-bottom:8px}
.rec-list{display:grid;gap:10px}
.rec-item{border:1.5px solid var(--line);border-radius:14px;background:#fff;overflow:hidden;transition:border-color .15s}
.rec-item.open{border-color:var(--accent)}
.rec-head{width:100%;border:0;border-radius:0;background:transparent;padding:16px 18px;display:flex;justify-content:space-between;align-items:center;gap:12px;text-align:left}
.rec-head:hover:not(:disabled){background:#f8fafc}
.rec-head strong{display:block;font-size:.98rem;color:var(--ink)}
.rec-head small{display:block;font-size:.83rem;font-weight:400;color:var(--muted);margin-top:2px}
.rec-body{padding:0 18px 18px;border-top:1px solid #f1f5f9;display:grid;gap:14px;padding-top:14px}
.btn-row{display:flex;gap:10px;flex-wrap:wrap}

.modal{border:0;border-radius:18px;padding:26px;max-width:480px;width:calc(100% - 32px);box-shadow:0 24px 64px rgba(15,23,42,.24);color:var(--ink)}
.modal::backdrop{background:rgba(15,23,42,.52)}
.modal h2{font-size:1.18rem;margin-bottom:10px}
.modal p{color:var(--muted);font-size:.92rem}
.confirm-summary{font-size:.8rem;white-space:pre-wrap;word-break:break-all;background:#f1f5f9;padding:10px 12px;border-radius:10px;margin-top:12px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.modal .actions{display:flex;justify-content:flex-end;gap:10px;margin-top:20px}
.folder-list{display:flex;flex-direction:column;gap:4px;height:240px;overflow:auto;margin-top:10px}
.folder-list button{text-align:left;font-weight:500;border-color:transparent;min-height:38px;padding:6px 10px}
.folder-path{font-size:.82rem;color:var(--muted);word-break:break-all;margin:8px 0}

@media(max-width:660px){
  .shell{padding:18px 14px 48px}
  .home-grid,.grid2{grid-template-columns:1fr}
  .card{padding:20px}
}
'''

BODY = r'''
<div class="shell">
  <header class="top">
    <div class="brand" id="brand-home">
      <div><h1 data-i18n="title"></h1><p data-i18n="subtitle"></p></div>
    </div>
    <div class="top-right">
      <div class="lang-switch" role="group" aria-label="Language">
        <button type="button" id="lang-en" data-lang="en" aria-pressed="true">EN</button>
        <button type="button" id="lang-ja" data-lang="ja" aria-pressed="false">日本語</button>
      </div>
    </div>
  </header>

  <div id="alert" class="alert" role="alert" hidden></div>

  <!-- Screen 0: Home -->
  <section id="view-home" class="home-wrap">
    <h2 data-i18n="home_title"></h2>
    <div class="home-grid">
      <button type="button" class="home-card" id="go-install">
        <div class="hc-icon"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0-4-4m4 4 4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg></div>
        <strong data-i18n="install_tab"></strong>
        <span data-i18n="home_install_desc"></span>
      </button>
      <button type="button" class="home-card rec" id="go-recovery">
        <div class="hc-icon"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5"/></svg></div>
        <strong data-i18n="recovery_tab"></strong>
        <span data-i18n="home_recovery_desc"></span>
      </button>
    </div>
  </section>

  <!-- Active Flow Container -->
  <section id="view-flow" hidden>
    <div class="flow-nav">
      <button type="button" class="ghost" id="btn-home">← <span data-i18n="home_back"></span></button>
      <div class="stepper" id="stepper"></div>
    </div>

    <!-- Step 1: Prepare (shared by Install & Recovery) -->
    <div class="card" id="step-prepare">
      <h2 data-i18n="prep_title"></h2>
      <div class="prep-list">
        <div class="prep-item"><p data-i18n="prep_uart"></p></div>
        <div class="prep-item"><p data-i18n="prep_lan"></p></div>
        <div class="prep-item">
          <p data-i18n="prep_ip"></p>
          <p class="prep-sub" id="os-guide"></p>
          <div class="prep-mono" id="os-fields"></div>
          <p class="prep-sub"><a id="network-doc" target="_blank" rel="noreferrer" data-i18n="os_doc"></a></p>
        </div>
      </div>
      <div class="actions-bar right">
        <button type="button" class="primary" id="btn-prep-next" data-i18n="next_btn"></button>
      </div>
    </div>

    <!-- Step 2: Connect (shared by Install & Recovery) -->
    <div class="card" id="step-connect" hidden>
      <h2 data-i18n="connection"></h2>
      <p class="sub" data-i18n="connection_help"></p>
      <div class="stack-fields">
        <div class="field">
          <div class="label-row">
            <label for="uart-select" data-i18n="serial"></label>
            <button type="button" class="link-btn" id="uart-refresh" data-i18n="refresh_ports"></button>
          </div>
          <select id="uart-select"></select>
          <div id="uart-manual-wrap" hidden>
            <input type="text" id="uart-manual" placeholder="/dev/cu.usbserial-..." autocomplete="off">
          </div>
        </div>
        <div class="field">
          <div class="label-row">
            <label for="address" data-i18n="address"></label>
            <button type="button" class="link-btn" id="ip-refresh" data-i18n="refresh_ports"></button>
          </div>
          <select id="address"></select>
          <div id="manual-ip-wrap" hidden>
            <input type="text" id="manual-address" placeholder="192.168.3.250" inputmode="decimal" autocomplete="off">
          </div>
        </div>
      </div>

      <div class="actions-bar">
        <button type="button" id="btn-conn-back" data-i18n="back"></button>
        <button type="button" class="primary" id="btn-connect" data-i18n="connect_btn"></button>
      </div>
    </div>

    <!-- Install Step 2: Image -->
    <div class="card" id="step-install-image" hidden>
      <div id="already-installed-box" class="notice" hidden>
        <p data-i18n="already_installed"></p>
        <div class="mt10"><button type="button" class="primary" id="switch-to-rec" data-i18n="go_recovery"></button></div>
      </div>
      <div id="install-image-body">
        <h2 data-i18n="image_section"></h2>
        <div class="mt16" id="image-widget">
          <div class="drop" id="drop">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 16V4m-4 4 4-4 4 4M4 15v5h16v-5"/></svg>
            <p id="drop-label" data-i18n="drop"></p>
            <strong data-i18n="choose_file"></strong>
            <input id="file" type="file" accept=".bin,application/octet-stream">
          </div>
          <progress id="upload-progress" max="100" hidden></progress>
          <div id="hash-box" class="mt12">
            <div class="field">
              <label data-i18n="computed"></label>
              <div class="hash-row">
                <span class="hash-val empty" id="hash" data-i18n="hash_wait"></span>
                <span class="badge" id="hash-badge" hidden></span>
              </div>
            </div>
            <div class="field mt12">
              <label for="trusted" data-i18n="trusted"></label>
              <input type="text" id="trusted" spellcheck="false" autocomplete="off" maxlength="64">
            </div>
          </div>
        </div>
        <div class="actions-bar">
          <button type="button" id="btn-img-back" data-i18n="back"></button>
          <button type="button" class="primary" id="btn-img-next" data-i18n="next_btn"></button>
        </div>
      </div>
    </div>

    <!-- Install Step 3: Storage Layout -->
    <div class="card" id="step-install-layout" hidden>
      <h2 data-i18n="layout_section"></h2>
      <div class="radio-cards mt16">
        <label class="rcard"><input type="radio" name="layout" value="four" checked><span><strong data-i18n="four"></strong><small data-i18n="four_desc"></small></span></label>
        <label class="rcard"><input type="radio" name="layout" value="three"><span><strong data-i18n="three"></strong><small data-i18n="three_desc"></small></span></label>
      </div>
      <div class="diagram"><div class="dlabel" data-i18n="before"></div><div id="before-bar"></div></div>
      <div class="diagram"><div class="dlabel" data-i18n="after"></div><div id="after-bar"></div></div>
      <p class="hint mt10" id="usage-line"></p>
      <p id="kernel-warning" class="notice" role="alert" hidden></p>
      <p id="usage-warning" class="notice" hidden></p>
      <details class="soft" id="size-details">
        <summary data-i18n="customize_size"></summary>
        <div class="inner">
          <dl class="fit-sizes" id="fit-size-info">
            <dt data-i18n="fit_payload"></dt><dd id="fit-payload-size">—</dd>
            <dt data-i18n="fit_minimum"></dt><dd id="fit-minimum-size">—</dd>
            <dt data-i18n="fit_recommended"></dt><dd id="fit-recommended-size">—</dd>
          </dl>
          <div class="field mt12">
            <label for="kernel-size" data-i18n="fit_capacity"></label>
            <input id="kernel-size" type="number" step="0.00390625" inputmode="decimal" aria-describedby="fit-capacity-help kernel-warning">
            <p class="hint" id="fit-capacity-help" data-i18n="fit_capacity_help"></p>
          </div>
          <div class="field mt12">
            <label for="stock-size" data-i18n="stock_size"></label>
            <input id="stock-size" type="number" min="32" step="1" value="512">
          </div>
        </div>
      </details>
      <div class="actions-bar">
        <button type="button" id="btn-layout-back" data-i18n="back"></button>
        <button type="button" class="primary" id="btn-layout-next" data-i18n="next_btn"></button>
      </div>
    </div>

    <!-- Install Step 5: Protection & Backup -->
    <div class="card" id="step-install-backup" hidden>
      <div class="section">
        <h2 data-i18n="backup_section"></h2>
        <div class="field mt14">
          <label for="backup" data-i18n="backup"></label>
          <div class="inline">
            <input type="text" id="backup" autocomplete="off">
            <button type="button" id="browse" data-i18n="browse"></button>
          </div>
        </div>
        <label class="check-line mt12"><input type="checkbox" id="skip-backup" disabled><span data-i18n="skip_backup"></span></label>
        <p id="skip-backup-warn" class="notice" data-i18n="skip_backup_warn" hidden></p>
      </div>
      <div class="section">
        <h3 data-i18n="options_section"></h3>
        <label class="check-line"><input type="checkbox" id="prevent-updates" checked><span data-i18n="prevent"></span></label>
      </div>
      <div class="actions-bar">
        <button type="button" id="btn-backup-back" data-i18n="back"></button>
        <button type="button" class="primary" id="btn-start-install" data-i18n="start_install"></button>
      </div>
    </div>

    <!-- Recovery Step 3: Choose Action -->
    <div class="card" id="step-recovery-choose" hidden>
      <h2 data-i18n="recovery_tab"></h2>
      <div class="rec-group-title mt16" data-i18n="device_status"></div>
      <div class="summary-strip">
        <span class="badge" id="state-badge"></span>
        <span><span data-i18n="priority"></span>: <strong id="state-slot">-</strong></span>
        <span><span data-i18n="fota_status"></span>: <strong id="state-fota">-</strong></span>
      </div>
      <div class="diagram"><div id="current-bar"></div></div>

      <div class="rec-group">
        <div class="rec-group-title" data-i18n="rec_group_storage"></div>
        <div class="rec-list">
          <div class="rec-item" data-rec="reflash">
            <button type="button" class="rec-head"><span><strong data-i18n="reflash"></strong><small data-i18n="reflash_desc"></small></span><span>▾</span></button>
            <div class="rec-body" hidden>
              <div id="reflash-image-slot"></div>
              <div class="btn-row"><button type="button" class="primary" data-action="reflash" data-i18n="run_reflash"></button></div>
            </div>
          </div>

          <div class="rec-item" data-rec="format">
            <button type="button" class="rec-head"><span><strong data-i18n="format"></strong><small id="format-desc" data-i18n="format_desc"></small></span><span>▾</span></button>
            <div class="rec-body" hidden>
              <div class="btn-row"><button type="button" class="danger solid" data-action="format-data" data-i18n="run_format-data"></button></div>
            </div>
          </div>

          <div class="rec-item" data-rec="rollback">
            <button type="button" class="rec-head"><span><strong data-i18n="rollback"></strong><small data-i18n="rollback_desc"></small></span><span>▾</span></button>
            <div class="rec-body" hidden>
              <div class="field">
                <label for="recovery-backup" data-i18n="original_backup"></label>
                <div class="inline">
                  <input type="text" id="recovery-backup" autocomplete="off">
                  <button type="button" id="recovery-browse" data-i18n="browse"></button>
                </div>
              </div>
              <div class="btn-row"><button type="button" class="danger solid" data-action="rollback" data-i18n="run_rollback"></button></div>
            </div>
          </div>
        </div>
      </div>

      <div class="rec-group">
        <div class="rec-group-title" data-i18n="rec_group_boot"></div>
        <div class="rec-list">
          <div class="rec-item" data-rec="slot">
            <button type="button" class="rec-head"><span><strong data-i18n="slot"></strong><small data-i18n="slot_desc"></small></span><span>▾</span></button>
            <div class="rec-body" hidden>
              <div class="btn-row">
                <button type="button" data-action="boot-slot" data-slot="a" data-i18n="slot_a"></button>
                <button type="button" data-action="boot-slot" data-slot="b" data-i18n="slot_b"></button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="rec-group">
        <div class="rec-group-title" data-i18n="rec_group_stock"></div>
        <div class="rec-list">
          <div class="rec-item" data-rec="fota">
            <button type="button" class="rec-head"><span><strong data-i18n="fota_title"></strong><small id="fota-desc" data-i18n="fota_desc"></small></span><span>▾</span></button>
            <div class="rec-body" hidden>
              <div class="btn-row">
                <button type="button" data-action="fota" data-mode="disable" data-i18n="disable_fota"></button>
                <button type="button" data-action="fota" data-mode="enable" data-i18n="enable_fota"></button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="actions-bar">
        <button type="button" id="btn-rec-back" data-i18n="back"></button>
      </div>
    </div>

    <!-- Running / Progress Screen -->
    <div class="card center-state" id="step-running" hidden>
      <div class="spinner" id="run-spinner"></div>
      <h2 id="run-title"></h2>
      <p class="sub" id="run-sub"></p>
      <p class="notice" id="reconnecting" data-i18n="reconnecting" role="status" aria-live="polite" hidden></p>

      <ul class="checklist" id="setup-checklist" hidden></ul>

      <div id="manual-cmd-box" class="mt18 left" hidden>
        <p class="hint mb6" data-i18n="paste_cmd"></p>
        <textarea id="bootstrap" readonly rows="4" spellcheck="false"></textarea>
        <div class="btn-row mt10">
          <button type="button" class="primary" id="copy" data-i18n="copy"></button>
        </div>
      </div>

      <p class="hint" id="progress-label"></p>
    </div>

    <!-- Done Screen -->
    <div class="card center-state" id="step-done" hidden>
      <div class="done-icon"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg></div>
      <h2 id="done-title"></h2>
      <p class="sub" id="done-sub"></p>
      <div class="btn-row center-row mt24">
        <button type="button" id="btn-done-actions" data-i18n="back_to_actions" hidden></button>
        <button type="button" class="primary" id="btn-done-home" data-i18n="return_home"></button>
      </div>
    </div>
  </section>
</div>

<dialog id="confirm" class="modal" aria-labelledby="confirm-title">
  <h2 id="confirm-title" data-i18n="confirm_title"></h2>
  <p id="confirm-message"></p>
  <div id="confirm-summary" class="confirm-summary"></div>
  <label class="check-line mt16"><input id="confirm-check" type="checkbox"><span data-i18n="confirm_check"></span></label>
  <div class="actions">
    <button type="button" id="confirm-cancel" data-i18n="cancel"></button>
    <button type="button" id="confirm-run" class="danger solid" disabled></button>
  </div>
</dialog>

<dialog id="folders" class="modal" aria-labelledby="folder-title">
  <h2 id="folder-title" data-i18n="folder_title"></h2>
  <p id="folder-help"></p>
  <select id="folder-root" class="mt12"></select>
  <p id="folder-path" class="folder-path"></p>
  <p id="folder-error" class="alert" hidden></p>
  <button type="button" id="folder-up" data-i18n="up"></button>
  <div id="folder-list" class="folder-list"></div>
  <div class="actions">
    <button type="button" id="folder-cancel" data-i18n="cancel"></button>
    <button type="button" id="folder-use" class="primary" data-i18n="select_folder"></button>
  </div>
</dialog>
<script src="/assets/ui.js" defer></script>
'''


def html_page(language='en'):
    language = language if language in TEXT else 'en'
    import re
    body = re.sub(
        r'(<(?:h[123]|p|span|small|strong|summary|button|label|div)[^>]*data-i18n="([^"]+)"[^>]*>)(</[^>]+>)',
        lambda m: m[1] + html.escape(TEXT[language][m[2]]) + m[3],
        BODY,
    )
    return (
        '<!doctype html><html lang="' + language + '"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Air Terminal 6</title>'
        '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 24 24\'%3E'
        '%3Crect width=\'24\' height=\'24\' rx=\'5\' fill=\'%23002b49\'/%3E'
        '%3Cpath d=\'M7 7h10v10H7z\' fill=\'none\' stroke=\'%2300b5e2\' stroke-width=\'2\'/%3E%3C/svg%3E">'
        '<link rel="stylesheet" href="/assets/ui.css"></head><body>' + body + '</body></html>'
    )


SCRIPT = '"use strict";\nconst I18N = ' + json.dumps(TEXT, ensure_ascii=False).replace('<', '\\u003c') + ';\n' + r'''
const $=id=>document.getElementById(id);
let lang=document.documentElement.lang||'en',mode='home',step=1,config=null,ports=[],image=null,busy=false,currentJob=null,cursor=0,folderState=null,folderReq=0,folderTarget='backup';
const frag=new URLSearchParams(location.hash.slice(1)),nt=frag.get('token');
if(nt){sessionStorage.setItem('air6-key',nt);history.replaceState(null,'',location.pathname+location.search)}
const key=sessionStorage.getItem('air6-key')||'';
window.addEventListener('hashchange',()=>{if(new URLSearchParams(location.hash.slice(1)).has('token'))location.reload()});
window.addEventListener('beforeunload',e=>{if(busy){e.preventDefault();e.returnValue=''}});
const detectedOs=/Win/i.test(navigator.platform||navigator.userAgent)?'win':/Mac/i.test(navigator.platform||navigator.userAgent)?'mac':'linux';
const t=k=>{const s=I18N[lang][k]??k;return detectedOs==='mac'?s.replace(/\bPC\b/g,'Mac'):s};

class FetchError extends Error {}
async function api(path,data){
  let r;
  try{r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',headers:{'X-Air6-Token':key,...(data===undefined?{}:{'Content-Type':'application/json'})},body:data===undefined?undefined:JSON.stringify(data),cache:'no-store'})}
  catch{throw new FetchError(t('connect_error'))}
  if(r.status>=500||r.status===408||r.status===429)throw new FetchError(t('connect_error'));
  let v;
  try{v=await r.json()}
  catch(e){if(e instanceof TypeError)throw new FetchError(t('connect_error'));throw e}
  if(!r.ok)throw Error(r.status===403?t('auth_error'):v.error);
  return v;
}
function showErr(e){$('alert').textContent=e.message||String(e);$('alert').hidden=false}
function clearErr(){$('alert').hidden=true}
function size(b){if(b<1024)return b+' B';if(b<1048576)return (b/1024).toFixed(1)+' KiB';return b>=1073741824?(b/1073741824).toFixed(2)+' GiB':(b/1048576).toFixed(b%1048576?1:0)+' MiB'}
function inspection(){return config?.snapshot?.inspection||null}
function verified(){
  if(!image)return false;
  const ent=$('trusted').value.trim().toLowerCase();
  if(!ent)return true;
  return /^[a-f0-9]{64}$/.test(ent)&&image.sha256===ent;
}

function renderOsGuide(){
  $('os-guide').textContent=t(detectedOs+'_guide');
  $('os-fields').textContent=t(detectedOs+'_fields');
  $('network-doc').href={mac:'https://support.apple.com/guide/mac-help/mh14129/mac',win:'https://support.microsoft.com/en-us/windows/experience/connectivity-networking/essential-network-settings-and-tasks-in-windows',linux:'https://help.gnome.org/gnome-help/net-fixed-ip-address.html.en'}[detectedOs];
}

function renderPorts(){
  const sel=$('uart-select'),prev=sel.value;
  sel.replaceChildren();
  if(ports.length){
    for(const p of ports)sel.add(new Option(p,p));
  }else{
    sel.add(new Option(t('serial_none'),''));
  }
  sel.add(new Option(t('serial_manual'),'__manual__'));
  if(prev&&(ports.includes(prev)||prev==='__manual__'))sel.value=prev;
  else if(ports.length)sel.value=ports[0];
  else sel.value='';
  $('uart-manual-wrap').hidden=sel.value!=='__manual__';
  syncButtons();
}

function renderAddresses(){
  if(!config)return;
  const sel=$('address'),prev=sel.value;
  sel.replaceChildren();
  const list=config.addresses.filter(a=>!a.loopback).sort((a,b)=>(b.address==='192.168.3.250')-(a.address==='192.168.3.250'));
  for(const r of list)sel.add(new Option(r.address+' ('+r.interface+')',r.address));
  sel.add(new Option(t('manual'),'manual'));
  if(prev&&(list.some(a=>a.address===prev)||prev==='manual'))sel.value=prev;
  else sel.value=list[0]?.address||'manual';
  $('manual-ip-wrap').hidden=sel.value!=='manual';
  syncButtons();
}

function uartValue(){
  const v=$('uart-select').value;
  return v==='__manual__'?$('uart-manual').value.trim():v;
}
function ipValue(){return $('address').value==='manual'?$('manual-address').value.trim():$('address').value}
function connParams(){
  return {listen:ipValue(),advertise:config?.advertise||'',port:0,uart:uartValue()};
}

function renderBar(target,segments){
  const el=$(target);el.replaceChildren();
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox','0 0 1000 24');svg.classList.add('pbar');
  const total=segments.reduce((s,x)=>s+Math.max(0,x[1]),0)||1;
  let x=0;
  const leg=document.createElement('div');leg.className='legend';
  for(const [name,sec,col] of segments){
    if(sec<=0)continue;
    const w=sec/total*1000;
    const r=document.createElementNS(svg.namespaceURI,'rect');
    r.setAttribute('x',x);r.setAttribute('width',w+.2);r.setAttribute('height',24);r.setAttribute('class','storage-'+col);
    svg.append(r);x+=w;
    const sp=document.createElement('span'),ic=document.createElement('i');
    ic.className='storage-'+col;
    sp.append(ic,document.createTextNode(t(name)+' '+size(sec*512)));
    leg.append(sp);
  }
  el.append(svg,leg);
}

function exactCapacity(bytes){return bytes%1048576===0?(bytes/1048576)+' MiB':(bytes/1024).toLocaleString()+' KiB'}

function renderStorage(){
  const st=inspection(),parts=st?.partitions;
  const span=parts?Object.entries(parts).filter(([n])=>Number(n)>=43).reduce((s,[,p])=>s+p.size,0):6203264;
  const prot=parts?parts[43].start:1464384;
  const stock=Number($('stock-size').value)*2048;
  const four=document.querySelector('[name=layout]:checked').value==='four';
  const fit=image?.fit,field=$('kernel-size');
  if(fit&&field.dataset.image!==image.sha256){
    field.value=fit.recommended_bytes/1048576;field.dataset.image=image.sha256;
  }
  if(fit)field.min=fit.minimum_bytes/1048576;
  const boot=Number(field.value)*2048;
  const rootMinimum=Math.max(262144,(fit?.root_minimum_bytes||134217728)/512);
  const maxBoot=Math.floor((span-stock-(four?1048576+32768:rootMinimum))/8)*8;
  field.max=Math.max(0,maxBoot/2048);
  $('fit-payload-size').textContent=fit?fit.fit_bytes.toLocaleString()+' bytes ('+size(fit.fit_bytes)+')':'—';
  $('fit-minimum-size').textContent=fit?exactCapacity(fit.minimum_bytes):'—';
  $('fit-recommended-size').textContent=fit?exactCapacity(fit.recommended_bytes):'—';
  let kernelError=!fit?t('fit_choose'):!Number.isSafeInteger(boot)||boot<=0||boot%8?t('fit_alignment'):boot*512<fit.minimum_bytes?t('fit_too_small')+' '+exactCapacity(fit.minimum_bytes):boot>maxBoot?t('fit_too_large')+' '+exactCapacity(Math.max(0,maxBoot)*512):'';
  $('kernel-warning').hidden=!kernelError;$('kernel-warning').textContent=kernelError;
  const root=four?1048576:span-stock-boot;
  const data=span-stock-boot-root;
  renderBar('before-bar',[['protected',prot,'protected'],['stock_data',span,'stock']]);
  renderBar('after-bar',[['protected',prot,'protected'],['stock_data',stock,'stock'],['boot',Number.isFinite(boot)?boot:0,'boot'],['openwrt',root,'root'],['data',data,'data']]);
  const u=st?.p43_usage;
  $('usage-line').textContent=u?(t('usage')+': '+size(u.used_bytes)+' · '+t('minimum')+': '+size(u.estimated_minimum_bytes)):'';
  const over=u&&u.used_bytes>536870912;
  const layoutBad=!Number.isInteger(stock)||stock<65536||root<rootMinimum||data<0||(four&&data<32768)||(u&&stock*512<Math.max(u.used_bytes,u.estimated_minimum_bytes));
  const bad=!!kernelError||layoutBad;
  if(over)$('size-details').open=true;
  $('usage-warning').hidden=!over&&(!layoutBad||!!kernelError);
  $('usage-warning').textContent=[over?t('usage_warn'):'',layoutBad&&!kernelError?t('size_bad'):''].filter(Boolean).join(' ');
  $('btn-start-install').dataset.bad=String(bad);
  syncButtons();
}

function renderRecoveryState(){
  const st=inspection(),fota=config?.snapshot?.fota;
  if(!st)return;
  const inst=st.state==='installed';
  $('state-badge').textContent=t(inst?'installed_badge':'stock_badge');
  $('state-slot').textContent='Slot '+st.boot_control.preferred_slot.toUpperCase();
  $('state-fota').textContent=fota?('A: '+t(fota.slots.a.enabled===0?'on':'off')+' / B: '+t(fota.slots.b.enabled===0?'on':'off')):t('unknown');
  const segs=[['protected',st.partitions[43].start,'protected']];
  for(const [n,k,c] of [[43,'stock_data','stock'],[44,'boot','boot'],[45,'openwrt','root'],[46,'data','data']])
    if(st.partitions[n])segs.push([k,st.partitions[n].size,c]);
  renderBar('current-bar',segs);
  const canFmt=inst&&!!st.partitions[46];
  $('format-desc').textContent=t(canFmt?'format_desc':'format_disabled');
  document.querySelector('[data-action=format-data]').disabled=busy||!canFmt;
  $('fota-desc').textContent=t('fota_desc');
  document.querySelectorAll('[data-action=fota]').forEach(b=>b.disabled=busy);
}

function renderHash(){
  $('trusted').placeholder=t('trusted_placeholder');
  if(!image){$('hash').textContent=t('hash_wait');$('hash').className='hash-val empty'}
  else{$('hash').textContent=image.sha256;$('hash').className='hash-val'}
  const b=$('hash-badge'),ent=$('trusted').value.trim().toLowerCase();
  if(!image||!ent){b.hidden=true;syncButtons();return}
  b.hidden=false;
  const ok=verified();
  b.textContent=t(ok?'hash_match':'hash_mismatch');
  b.className='badge '+(ok?'':'err');
  syncButtons();
}

function renderStepper(){
  const el=$('stepper');el.replaceChildren();
  const keys=mode==='install'?['step_prepare','step_connect','step_image','step_layout','step_backup_opt','step_run','step_done']:['step_prepare','step_connect','rec_step_choose','rec_step_run'];
  keys.forEach((k,i)=>{
    const n=i+1,sp=document.createElement('span');
    sp.className='step-pill'+(step===n?' active':step>n?' done':'');
    sp.textContent=(step>n?'✓ ':n+'. ')+t(k);
    el.append(sp);
  });
}

function renderView(){
  $('view-home').hidden=mode!=='home';
  $('view-flow').hidden=mode==='home';
  if(mode==='home')return;
  renderStepper();
  $('step-prepare').hidden=step!==1||busy;
  $('step-connect').hidden=step!==2||busy;
  $('step-install-image').hidden=!(mode==='install'&&step===3&&!busy);
  $('step-install-layout').hidden=!(mode==='install'&&step===4&&!busy);
  $('step-install-backup').hidden=!(mode==='install'&&step===5&&!busy);
  $('step-recovery-choose').hidden=!(mode==='recovery'&&step===3&&!busy);
  $('step-running').hidden=!busy;
  $('step-done').hidden=!(!busy&&((mode==='install'&&step===7)||(mode==='recovery'&&step===4)));
  if(mode==='install'&&step===3){
    $('install-image-body').querySelector('h2').after($('image-widget'));
    const inst=inspection()?.state==='installed';
    $('already-installed-box').hidden=!inst;
    $('install-image-body').hidden=inst;
  }
  if(mode==='install'&&step===4)renderStorage();
  if(mode==='recovery'&&step===3){
    $('reflash-image-slot').append($('image-widget'));
    renderRecoveryState();
  }
  syncButtons();
}

function syncButtons(){
  const hasIp=!!ipValue(),hasUart=!!uartValue(),skip=false;
  $('backup').disabled=skip;$('browse').disabled=skip;
  $('skip-backup-warn').hidden=!skip;
  $('btn-connect').disabled=busy||!hasIp||!hasUart;
  $('btn-img-next').disabled=busy||!verified();
  $('btn-layout-next').disabled=busy||$('btn-start-install').dataset.bad==='true';
  $('btn-start-install').disabled=busy||!verified()||$('btn-start-install').dataset.bad==='true'||(!skip&&!$('backup').value.trim());
  const refBtn=document.querySelector('[data-action=reflash]');
  if(refBtn)refBtn.disabled=busy||!verified();
  const rbBtn=document.querySelector('[data-action=rollback]');
  if(rbBtn)rbBtn.disabled=busy||!$('recovery-backup').value.trim();
}

function translate(){
  document.documentElement.lang=lang;
  for(const l of ['en','ja'])$('lang-'+l).setAttribute('aria-pressed',String(l===lang));
  document.querySelectorAll('[data-i18n]').forEach(el=>el.textContent=t(el.dataset.i18n));
  $('backup').placeholder=t('backup_placeholder');
  $('recovery-backup').placeholder=t('backup_placeholder');
  renderOsGuide();renderPorts();renderAddresses();renderHash();renderStorage();renderRecoveryState();renderStepper();
}

function confirmOp(action,params,plan){
  return new Promise(res=>{
    const d=$('confirm');
    const keyName=action==='setup'&&params.skip_backup?'confirm_setup_skip':'confirm_'+action+(action==='fota'?'_'+params.mode:'');
    const btnKey=action==='fota'?'run_fota_'+params.mode:action==='boot-slot'?'run_slot_'+params.slot:'run_'+action;
    $('confirm-message').textContent=t(keyName);
    $('confirm-run').textContent=t(btnKey);
    const lines=[];
    if(action==='setup'){lines.push(t(params.p45_sectors==null?'three':'four'));lines.push(t('fit_capacity')+': '+exactCapacity(params.p44_sectors*512))}
    if(action==='setup'&&params.prevent_updates)lines.push(t('prevent'));
    if(params.slot)lines.push('Slot '+params.slot.toUpperCase());
    if(plan.boot_before){
      const before=plan.boot_before,after=plan.boot_after;
      lines.push('Slot '+before.preferred_slot.toUpperCase()+' → '+after.preferred_slot.toUpperCase());
      lines.push('Retry A/B '+before.a.retry+'/'+before.b.retry+' → '+after.a.retry+'/'+after.b.retry);
      lines.push('Warm '+after.warm.path+' / Cold '+after.cold.path);
    }
    if(plan.misc_write)lines.push('misc +2048 / 512 B ('+plan.misc_write.reason+')');
    lines.push(...plan.warnings);
    if(params.backup)lines.push(params.backup);
    if(params.sha256)lines.push('SHA-256: '+params.sha256.slice(0,16)+'...');
    $('confirm-summary').textContent=lines.join('\n');
    $('confirm-summary').hidden=!lines.length;
    $('confirm-check').checked=false;$('confirm-run').disabled=true;
    const done=v=>{d.close();d.oncancel=null;$('confirm-run').onclick=null;$('confirm-cancel').onclick=null;res(v)};
    $('confirm-check').onchange=()=>$('confirm-run').disabled=!$('confirm-check').checked;
    $('confirm-run').onclick=()=>done(true);
    $('confirm-cancel').onclick=()=>done(false);
    d.oncancel=e=>{e.preventDefault();done(false)};
    d.showModal();
  });
}

function buildParams(action,extra={}){
  const p={...connParams(),...extra};
  if(action==='rollback')p.backup=$('recovery-backup').value.trim();
  if(action==='setup'){
    p.backup=$('backup').value.trim();
  }
  if(['setup','reflash'].includes(action)){
    if(!verified())throw Error(t('hash_mismatch'));
    p.image=image.image;p.sha256=image.sha256;
  }
  if(action==='setup'){
    p.prevent_updates=$('prevent-updates').checked;
    p.p43_sectors=Number($('stock-size').value)*2048;
    p.p44_sectors=Number($('kernel-size').value)*2048;
    p.p45_sectors=document.querySelector('[name=layout]:checked').value==='four'?1048576:null;
  }
  return p;
}

async function runAction(action,extra={}){
  if(busy)return;clearErr();
  try{
    const params=buildParams(action,extra);
    let confirmation;
    if(action!=='inspect'){
      const review=await api('confirm',{action,params});
      if(!await confirmOp(action,params,review.plan))return;
      confirmation=review.confirmation;
    }
    busy=true;cursor=0;
    $('reconnecting').hidden=true;
    $('run-spinner').hidden=action==='inspect';
    $('run-title').textContent=t(action==='inspect'?'connecting':action==='setup'?'installing_title':'running_title');
    $('run-sub').textContent=t(action==='inspect'?'connecting_hint':'do_not_turn_off');
    $('setup-checklist').hidden=action!=='setup';
    $('manual-cmd-box').hidden=true;
    $('progress-label').textContent='';
    if(action==='setup')step=6;
    else if(mode==='recovery'&&action!=='inspect')step=4;
    renderView();
    const job=await api('jobs',{action,params,confirmation});
    await poll(job.id,action);
  }catch(e){
    busy=false;
    if(mode==='install'&&step===6)step=5;
    else if(mode==='recovery'&&step===4)step=3;
    renderView();showErr(e);
  }
}

async function poll(id,action){
  let bootStart=null;
  try{
    for(;;){
      let job;
      try{
        job=await api('jobs/'+id+'?after='+cursor);
      }catch(e){
        if(!(e instanceof FetchError))throw e;
        busy=true;
        $('reconnecting').textContent=t('reconnecting');
        $('reconnecting').hidden=false;
        await new Promise(r=>setTimeout(r,1500));
        continue;
      }
      $('reconnecting').hidden=true;
      currentJob=job;
      for(const ev of job.events){
        cursor=Math.max(cursor,ev.sequence);
      }
      $('manual-cmd-box').hidden=!job.bootstrap;
      if(job.bootstrap)$('bootstrap').value=job.bootstrap;
      if(action==='setup'&&job.steps){
        const labels={fota:'step_fota',backup:'step_backup',install:'step_install',slot:'step_slot'};
        $('setup-checklist').replaceChildren(...Object.entries(job.steps).map(([k,done])=>{
          const li=document.createElement('li');if(done)li.className='done';
          li.textContent=(done?'✓ ':'○ ')+t(labels[k]);return li;
        }));
      }
      if(action==='inspect'){
        const booting=job.phase==='booting'||job.phase==='running'||job.phase==='finishing';
        $('run-spinner').hidden=!booting;
        $('run-title').textContent=t(booting?'booting_title':'connecting');
        $('run-sub').textContent=t(booting?'booting_hint':'connecting_hint');
        if(booting){
          if(!bootStart)bootStart=Date.now();
          const sec=Math.floor((Date.now()-bootStart)/1000);
          $('progress-label').textContent=sec+t('elapsed_unit');
        }else{
          $('progress-label').textContent='';
        }
      }else{
        $('run-spinner').hidden=false;
        if(!bootStart)bootStart=Date.now();
        const sec=Math.floor((Date.now()-bootStart)/1000);
        $('progress-label').textContent=sec+t('elapsed_unit');
      }
      if(job.status==='complete'||job.status==='failed'){
        busy=false;
        await loadConfig();
        if(job.status==='failed'){
          if(action==='inspect')step=2;
          else if(action==='setup')step=5;
          else step=3;
          renderView();showErr(Error(job.error||'Failed'));
          return;
        }
        if(action==='inspect'){step=3;renderView();return}
        if(action==='setup'){
          $('recovery-backup').value=$('backup').value;
          step=7;$('done-title').dataset.i18n='done_title';$('done-sub').dataset.i18n='done_sub';
          $('done-title').textContent=t('done_title');$('done-sub').textContent=t('done_sub');
          $('btn-done-actions').hidden=true;renderView();return;
        }
        step=4;$('done-title').dataset.i18n='rec_done_title';$('done-sub').dataset.i18n='rec_done_sub';
        $('done-title').textContent=t('rec_done_title');$('done-sub').textContent=t('rec_done_sub');
        $('btn-done-actions').hidden=false;renderView();return;
      }
      await new Promise(r=>setTimeout(r,450));
    }
  }catch(e){$('reconnecting').hidden=true;busy=false;renderView();showErr(e)}
}

async function chooseFile(file){
  if(!file||busy)return;clearErr();image=null;renderHash();
  $('upload-progress').hidden=false;$('upload-progress').value=0;
  try{
    const res=await new Promise((resolve,reject)=>{
      const x=new XMLHttpRequest();x.open('POST','/api/upload');
      x.setRequestHeader('X-Air6-Token',key);x.setRequestHeader('Content-Type','application/octet-stream');
      x.upload.onprogress=e=>{if(e.lengthComputable)$('upload-progress').value=e.loaded/e.total*100};
      x.onload=()=>{try{const d=JSON.parse(x.responseText);x.status===200?resolve(d):reject(Error(d.error))}catch(e){reject(e)}};
      x.onerror=()=>reject(Error(t('connect_error')));
      x.send(file);
    });
    image=res;$('drop-label').textContent=file.name;$('hash').textContent=res.sha256;
    renderHash();renderStorage();
  }catch(e){showErr(e)}finally{$('upload-progress').hidden=true}
}

async function browse(root,rel=''){
  const r=++folderReq;folderState=null;$('folder-use').disabled=true;$('folder-up').disabled=true;$('folder-error').hidden=true;$('folder-list').replaceChildren();
  try{
    const res=await api('folders',{root,relative:rel});
    if(r!==folderReq)return;
    folderState=res;$('folder-use').disabled=false;$('folder-path').textContent=res.path;$('folder-up').disabled=res.parent===null;
    for(const d of res.directories){
      const b=document.createElement('button');b.type='button';b.textContent='📁 '+d.name;
      b.onclick=()=>browse(root,d.relative);$('folder-list').append(b);
    }
  }catch{if(r===folderReq){$('folder-error').hidden=false;$('folder-error').textContent=t('folder_error')}}
}
function applyFolderPath(target,picked){
  const d=new Date(),p=v=>String(v).padStart(2,'0');
  const stamp=''+d.getFullYear()+p(d.getMonth()+1)+p(d.getDate())+'-'+p(d.getHours())+p(d.getMinutes())+p(d.getSeconds());
  const sep=picked.includes('\\')?'\\':'/';
  $(target).value=target==='recovery-backup'?picked:picked.replace(/[\\/]+$/,'')+sep+'backup-'+stamp;
  syncButtons();
}
async function openFolders(target){
  folderTarget=target;
  try{
    const res=await api('pick-folder',{initial:$(target).value.trim(),prompt:t(target==='recovery-backup'?'folder_help_existing':'folder_help_new')});
    if(res.available){
      if(!res.cancelled&&res.path)applyFolderPath(target,res.path);
      return;
    }
  }catch{}
  $('folder-root').replaceChildren(...config.roots.map(r=>new Option(r.id==='home'?t('home_root'):r.id==='files'?t('files_root'):r.label,r.id)));
  $('folder-help').textContent=t(target==='recovery-backup'?'folder_help_existing':'folder_help_new');
  $('folders').showModal();browse($('folder-root').value);
}

async function refreshPorts(){
  try{ports=(await api('serial-ports')).ports||[];renderPorts()}catch(e){showErr(e)}
}
async function loadConfig(){
  config=await api('config');
  renderAddresses();renderStorage();renderRecoveryState();
}

// Wire events
document.querySelectorAll('[data-lang]').forEach(b=>b.onclick=()=>{lang=b.dataset.lang;translate()});
$('brand-home').onclick=$('btn-home').onclick=$('btn-done-home').onclick=async()=>{
  if(busy){
    if(!currentJob?.can_cancel)return;
    try{await api('cancel',{id:currentJob.id})}catch{}
    busy=false;
  }
  mode='home';step=1;clearErr();renderView();
};
$('go-install').onclick=()=>{mode='install';step=1;clearErr();renderView()};
$('go-recovery').onclick=$('switch-to-rec').onclick=()=>{mode='recovery';step=1;clearErr();renderView()};
$('btn-prep-next').onclick=()=>{step=2;clearErr();renderView();Promise.all([refreshPorts(),loadConfig()]).catch(showErr)};
$('btn-conn-back').onclick=()=>{step=1;clearErr();renderView()};
$('btn-connect').onclick=()=>runAction('inspect');
$('btn-img-back').onclick=$('btn-rec-back').onclick=()=>{step=2;clearErr();renderView()};
$('btn-img-next').onclick=()=>{step=4;clearErr();renderView()};
$('btn-layout-back').onclick=()=>{step=3;clearErr();renderView()};
$('btn-layout-next').onclick=()=>{step=5;clearErr();renderView()};
$('btn-backup-back').onclick=()=>{step=4;clearErr();renderView()};
$('btn-start-install').onclick=()=>runAction('setup');
$('btn-done-actions').onclick=()=>{step=3;clearErr();renderView()};
$('uart-refresh').onclick=refreshPorts;
$('ip-refresh').onclick=loadConfig;
$('uart-select').onchange=()=>{$('uart-manual-wrap').hidden=$('uart-select').value!=='__manual__';syncButtons()};
$('uart-manual').oninput=$('manual-address').oninput=$('backup').oninput=$('recovery-backup').oninput=syncButtons;
$('skip-backup').onchange=syncButtons;
$('address').onchange=()=>{$('manual-ip-wrap').hidden=$('address').value!=='manual';syncButtons()};
$('trusted').oninput=renderHash;
$('stock-size').oninput=renderStorage;
$('kernel-size').oninput=renderStorage;
document.querySelectorAll('[name=layout]').forEach(el=>el.onchange=renderStorage);
$('file').onchange=()=>chooseFile($('file').files[0]);
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('drag')};
$('drop').ondragleave=()=>$('drop').classList.remove('drag');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('drag');chooseFile(e.dataTransfer.files[0])};
$('copy').onclick=async()=>{try{await navigator.clipboard.writeText($('bootstrap').value);$('copy').textContent=t('copied')}catch{$('bootstrap').select()}};
$('browse').onclick=()=>openFolders('backup');
$('recovery-browse').onclick=()=>openFolders('recovery-backup');
$('folder-root').onchange=()=>browse($('folder-root').value);
$('folder-up').onclick=()=>browse(folderState.root,folderState.parent||'');
$('folder-cancel').onclick=()=>$('folders').close();
$('folder-use').onclick=()=>{
  if(!folderState)return;
  applyFolderPath(folderTarget,folderState.path);
  $('folders').close();
};
document.querySelectorAll('.rec-head').forEach(h=>h.onclick=()=>{
  const item=h.closest('.rec-item'),wasOpen=item.classList.contains('open');
  document.querySelectorAll('.rec-item').forEach(x=>{x.classList.remove('open');x.querySelector('.rec-body').hidden=true});
  if(!wasOpen){item.classList.add('open');item.querySelector('.rec-body').hidden=false}
});
document.querySelectorAll('[data-action]').forEach(b=>b.onclick=()=>runAction(b.dataset.action,{...(b.dataset.slot?{slot:b.dataset.slot}:{}),...(b.dataset.mode?{mode:b.dataset.mode}:{})}));

translate();
renderView();
if(key){Promise.all([loadConfig(),refreshPorts()]).catch(showErr)}
'''
