# ElevenLabs（クラウドの声）の API キーを、このパソコンに覚えさせるスクリプト。
# キーはこのファイルにもチャットにも書きません。Windows のユーザー環境変数に保存します。
Write-Host "ElevenLabs の API キーを貼り付けて Enter を押してください（画面には表示されません）。"
$secure = Read-Host "APIキー" -AsSecureString
$key = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
if (-not $key) {
    Write-Host "キーが空でした。もう一度やり直してください。" -ForegroundColor Red
} else {
    [Environment]::SetEnvironmentVariable("ELEVENLABS_API_KEY", $key, "User")
    Write-Host "覚えました。Mochi を起動し直すと使えるようになります。" -ForegroundColor Green
}
Read-Host "Enter キーで閉じます"
