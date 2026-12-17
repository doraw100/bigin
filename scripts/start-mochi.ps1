# Mochi をダブルクリックで起動するためのスクリプト（Windows 用）。
# start-mochi.cmd から呼ばれます。API キーはこのファイルには書きません。
# -Phone を付けると（start-mochi-phone.cmd）、スマホをマイク・スピーカー・カメラにして話します。
param([switch]$Phone)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "Mochi の部品（.venv）が見つかりません。セットアップをやり直してください。" -ForegroundColor Red
    Read-Host "Enter キーで閉じます"
    exit 1
}

# すでに Mochi が動いていたら、2 つ目は起動しない（マイクの取り合いになるため）
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Mochi はもう動いているようです（保護者アプリの 8000 番が使用中）。" -ForegroundColor Yellow
    Write-Host "デスクトップの「Mochi を止める」で止めてから、もう一度起動してください。"
    Read-Host "Enter キーで閉じます"
    exit 1
}

# API キー：パソコンに保存済みならそれを使い、なければ聞く
$key = [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User")
if (-not $key) { $key = $env:ANTHROPIC_API_KEY }
if (-not $key) {
    Write-Host "Claude の API キーを貼り付けて Enter を押してください（画面には表示されません）。"
    $secure = Read-Host "APIキー" -AsSecureString
    $key = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
    if (-not $key.StartsWith("sk-ant-")) {
        Write-Host "API キーは sk-ant- で始まる文字列です。もう一度起動して貼り付けてください。" -ForegroundColor Red
        Read-Host "Enter キーで閉じます"
        exit 1
    }
    $save = Read-Host "このパソコンにキーを覚えさせて、次から聞かないようにしますか？ (y/n)"
    if ($save -eq "y") {
        [Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", $key, "User")
        Write-Host "覚えました。次からはダブルクリックだけで起動します。"
    }
}
$env:ANTHROPIC_API_KEY = $key

Write-Host ""
Write-Host "Mochi を起動します。終わるときは、このウィンドウを右上の × で閉じてください。" -ForegroundColor Green
Write-Host ""
# Mochi の声（Kokoro）。ほかに af_bella, af_nicole, af_sky, af_nova, bf_emma など
$voice = "af_heart"
# 声の高さ。1.0 がそのまま、1.15 で子どもっぽく、1.25 でもっと高く。話す速さは保護者アプリで変えられます
$pitch = 1.4

# 聞き取り（耳）。Gemini のキーがあれば Gemini（クラウド。英語も日本語も聞ける。2026-12-11 に決定）。
# キーは「set-gemini-key.cmd」で登録。つながらないときはパソコンの Whisper（base、英語と日本語）。
# キーがないときはパソコンの Whisper で英語だけ（base.en、このPCで約0.6秒）。
$env:GEMINI_API_KEY = [Environment]::GetEnvironmentVariable("GEMINI_API_KEY", "User")
$sttArgs = @("--stt-model", "base.en")
if ($env:GEMINI_API_KEY) { $sttArgs = @("--stt", "gemini", "--stt-model", "base", "--stt-language", "auto") }
# クラウドの声（ElevenLabs）。声の ID を入れるとクラウドの声で話す（キーは「ElevenLabsのキーを登録」で登録）。
# 空のままならパソコンの声（Kokoro）。クラウドの声の高さは $cloudPitch（1.0 がそのまま）
$cloudVoice = ""
$cloudPitch = 1.0
$env:ELEVENLABS_API_KEY = [Environment]::GetEnvironmentVariable("ELEVENLABS_API_KEY", "User")
$cloudArgs = @()
if ($cloudVoice -and $env:ELEVENLABS_API_KEY) { $cloudArgs = @("--cloud-voice", $cloudVoice, "--cloud-pitch", $cloudPitch) }

# Azure の声（2026-12-04 に決定）。キーと地域は「set-azure-speech-key.cmd」で登録。
# 登録がないとき・つながらないときはパソコンの声（Kokoro）。空にすると Kokoro に戻る。
# 女の子の子どもの声 en-US-AnaNeural。高さは $azurePitch（1.0 がそのまま。Ana はもともと子どもの声）
$azureVoice = "en-US-AnaNeural"
$azurePitch = 1.0
$env:AZURE_SPEECH_KEY = [Environment]::GetEnvironmentVariable("AZURE_SPEECH_KEY", "User")
$env:AZURE_SPEECH_REGION = [Environment]::GetEnvironmentVariable("AZURE_SPEECH_REGION", "User")
if ($azureVoice -and $env:AZURE_SPEECH_KEY -and $env:AZURE_SPEECH_REGION) {
    $cloudArgs += @("--azure-voice", $azureVoice, "--azure-pitch", $azurePitch)
}

# スマホモード：スマホの Chrome で https://<このPC>:8443/phone を開く。カメラもスマホのものを使う
$modeArgs = @("--no-camera")
if ($Phone) {
    $modeArgs = @("--phone")
    Write-Host "スマホモードで起動します（パソコンのマイクとスピーカーは使いません）。" -ForegroundColor Green
}

# GPT-Live（2026-12-17 に決定）：OpenAI のキーがあれば、スマホモードでは GPT-Live が聞いて・考えて・話す。
# キーは「set-openai-key.cmd」で登録（このパソコンにだけ置き、スマホには送らない）。
$env:OPENAI_API_KEY = [Environment]::GetEnvironmentVariable("OPENAI_API_KEY", "User")
if ($Phone -and $env:OPENAI_API_KEY) {
    $modeArgs += @("--brain", "live")
    Write-Host "会話は GPT-Live です（13 歳以上の登録した人とだけ話します）。" -ForegroundColor Green
} elseif ($Phone) {
    Write-Host "OpenAI のキーがないため、これまでの会話（聞き取り→Claude→声）で動きます。" -ForegroundColor Yellow
}

& $python -m mochi run @sttArgs --voice $voice --pitch $pitch @modeArgs @cloudArgs
Read-Host "Mochi が止まりました。Enter キーで閉じます"
