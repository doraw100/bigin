# Azure Speech（クラウドの声）のキーと地域を、このパソコンに覚えさせるスクリプト。
# キーはこのファイルにもチャットにも書きません。Windows のユーザー環境変数に保存します。
# 登録する前に、そのキーと地域で Azure に本当に入れるかを確かめます。
Write-Host "Azure Speech の「キー 1」を貼り付けて Enter を押してください（画面には表示されません）。"
Write-Host "貼り付けは、この黒い画面の中で右クリックです。"
$secure = Read-Host "キー" -AsSecureString
$key = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
Write-Host "地域（場所）を入力してください。例: japaneast（「キーとエンドポイント」の画面に書いてあります）"
$region = (Read-Host "地域").Trim().ToLower().Replace(" ", "")
if (-not $key -or -not $region) {
    Write-Host "キーか地域が空でした。もう一度やり直してください。" -ForegroundColor Red
} else {
    Write-Host "受け取ったキーは $($key.Length) 文字です（ふつうは 32 文字）。Azure に確かめています..."
    $ok = $false
    try {
        $r = Invoke-WebRequest -Method Post -Uri "https://$region.api.cognitive.microsoft.com/sts/v1.0/issueToken" `
            -Headers @{ "Ocp-Apim-Subscription-Key" = $key } -Body "" -UseBasicParsing -TimeoutSec 15
        $ok = ($r.StatusCode -eq 200)
    } catch {
        $code = $null
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        if ($code -eq 401) {
            Write-Host "このキーと地域では Azure に入れませんでした（401）。" -ForegroundColor Red
            Write-Host "「キーとエンドポイント」の画面の「キー 1」と「場所/地域」をもう一度確かめてください。" -ForegroundColor Red
        } else {
            Write-Host "Azure に確かめられませんでした: $($_.Exception.Message)" -ForegroundColor Red
            Write-Host "インターネットにつながっているか、地域の書き方（例: japaneast）を確かめてください。" -ForegroundColor Red
        }
    }
    if ($ok) {
        [Environment]::SetEnvironmentVariable("AZURE_SPEECH_KEY", $key, "User")
        [Environment]::SetEnvironmentVariable("AZURE_SPEECH_REGION", $region, "User")
        Write-Host "使えるキーでした。覚えました。Mochi を起動し直すと Azure の声で話します。" -ForegroundColor Green
    } else {
        Write-Host "登録はしていません。もう一度このファイルを開いてやり直してください。" -ForegroundColor Yellow
    }
}
Read-Host "Enter キーで閉じます"
