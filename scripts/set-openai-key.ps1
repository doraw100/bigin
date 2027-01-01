# OpenAI（GPT-Live の会話）の API キーを、このパソコンに覚えさせるスクリプト。
# キーはこのファイルにもチャットにも書きません。Windows のユーザー環境変数に保存します。
# 登録する前に、そのキーで GPT-Live が使えるかを確かめます。キーはスマホには送りません。
Write-Host "OpenAI の API キー（sk- で始まる文字列）を貼り付けて Enter を押してください（画面には表示されません）。"
Write-Host "貼り付けは、この黒い画面の中で右クリックです。"
$secure = Read-Host "キー" -AsSecureString
$key = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
if (-not $key) {
    Write-Host "キーが空でした。もう一度やり直してください。" -ForegroundColor Red
} else {
    Write-Host "受け取ったキーは $($key.Length) 文字です。OpenAI に確かめています..."
    $ok = $false
    try {
        $r = Invoke-WebRequest -Uri "https://api.openai.com/v1/models/gpt-live-1.1" `
            -Headers @{ "Authorization" = "Bearer $key" } -UseBasicParsing -TimeoutSec 15
        $ok = ($r.StatusCode -eq 200)
    } catch {
        $code = $null
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        if ($code -eq 401 -or $code -eq 403) {
            Write-Host "このキーでは OpenAI に入れませんでした（$code）。OpenAI の「API keys」の画面でキーをもう一度コピーしてください。" -ForegroundColor Red
        } elseif ($code -eq 404) {
            Write-Host "キーは使えますが、gpt-live-1.1 が見つかりませんでした（404）。このまま登録します。" -ForegroundColor Yellow
            $ok = $true
        } else {
            Write-Host "OpenAI に確かめられませんでした: $($_.Exception.Message)" -ForegroundColor Red
            Write-Host "インターネットにつながっているか確かめてください。" -ForegroundColor Red
        }
    }
    if ($ok) {
        [Environment]::SetEnvironmentVariable("OPENAI_API_KEY", $key, "User")
        Write-Host "使えるキーでした。覚えました。スマホモード（start-mochi-phone.cmd）で起動すると GPT-Live で話します。" -ForegroundColor Green
        Write-Host "OpenAI の画面で、月の上限額（Usage limits）も決めておくと安心です。" -ForegroundColor Green
    } else {
        Write-Host "登録はしていません。もう一度このファイルを開いてやり直してください。" -ForegroundColor Yellow
    }
}
Read-Host "Enter キーで閉じます"
