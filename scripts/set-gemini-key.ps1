# Gemini（クラウドの聞き取り）のキーを、このパソコンに覚えさせるスクリプト。
# キーはこのファイルにもチャットにも書きません。Windows のユーザー環境変数に保存します。
# 登録する前に、そのキーで Gemini に本当に入れるかを確かめます。
Write-Host "Google AI Studio で作った Gemini の API キーを貼り付けて Enter を押してください（画面には表示されません）。"
Write-Host "貼り付けは、この黒い画面の中で右クリックです。"
$secure = Read-Host "キー" -AsSecureString
$key = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
if (-not $key) {
    Write-Host "キーが空でした。もう一度やり直してください。" -ForegroundColor Red
} else {
    Write-Host "受け取ったキーは $($key.Length) 文字です（ふつうは 39 文字）。Gemini に確かめています..."
    $ok = $false
    try {
        $r = Invoke-WebRequest -Uri "https://generativelanguage.googleapis.com/v1beta/models/gemini-transcribe-live-1" `
            -Headers @{ "x-goog-api-key" = $key } -UseBasicParsing -TimeoutSec 15
        $ok = ($r.StatusCode -eq 200)
    } catch {
        $code = $null
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        if ($code -eq 400 -or $code -eq 401 -or $code -eq 403) {
            Write-Host "このキーでは Gemini に入れませんでした（$code）。AI Studio の「API キー」の画面でキーをもう一度コピーしてください。" -ForegroundColor Red
        } elseif ($code -eq 404) {
            Write-Host "キーは使えますが、聞き取りのモデルが見つかりませんでした（404）。このまま登録します。" -ForegroundColor Yellow
            $ok = $true
        } else {
            Write-Host "Gemini に確かめられませんでした: $($_.Exception.Message)" -ForegroundColor Red
            Write-Host "インターネットにつながっているか確かめてください。" -ForegroundColor Red
        }
    }
    if ($ok) {
        [Environment]::SetEnvironmentVariable("GEMINI_API_KEY", $key, "User")
        Write-Host "使えるキーでした。覚えました。Mochi を起動し直すと Gemini で聞き取ります（英語と日本語）。" -ForegroundColor Green
    } else {
        Write-Host "登録はしていません。もう一度このファイルを開いてやり直してください。" -ForegroundColor Yellow
    }
}
Read-Host "Enter キーで閉じます"
