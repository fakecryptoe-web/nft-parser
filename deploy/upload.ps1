# Отправляет парсер на сервер и запускает его там.
#   Первый раз:  .\deploy\upload.ps1 root@IP -WithData
#   Обновление:  .\deploy\upload.ps1 root@IP
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [switch]$WithData  # ещё и сессии с историей: только для первого переноса
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

$files = 'main.py', 'storage.py', 'login_accounts.py', 'requirements.txt', 'config.py',
         'deploy\install.sh', 'deploy\nftparser.service' | ForEach-Object { Join-Path $root $_ }

if ($WithData) {
    $local = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" |
        Where-Object { $_.CommandLine -match 'main\.py' }
    if ($local) {
        throw 'Похоже, парсер запущен на этом компьютере. Останови его: одна сессия не должна работать в двух местах.'
    }
    # Берём только те сессии, что указаны в config.py (ACCOUNTS).
    $config = Get-Content (Join-Path $root 'config.py') -Raw -Encoding UTF8
    $sessions = [regex]::Matches($config, '(?m)^[^#\r\n]*"session"\s*:\s*"([^"]+)"') |
        ForEach-Object { $_.Groups[1].Value + '.session' }
    if (-not $sessions) { throw 'В config.py не найдены сессии (ACCOUNTS).' }
    foreach ($name in $sessions) {
        $path = Join-Path $root $name
        if (-not (Test-Path $path)) { throw "Нет файла $name" }
        $files += $path
    }
    foreach ($name in 'results.db', 'accounts_state.json', 'reported_sellers.json',
                      'reported_usernames.json', 'rejected_usernames.json', 'pending_results.json') {
        $path = Join-Path $root $name
        if (Test-Path $path) { $files += $path }
    }
}

ssh $Server 'rm -rf nftparser_upload && mkdir -m 700 nftparser_upload'
if ($LASTEXITCODE) { throw 'Не удалось подключиться к серверу.' }
scp $files "${Server}:nftparser_upload/"
if ($LASTEXITCODE) { throw 'Не удалось скопировать файлы.' }
ssh -t $Server 'if [ $(id -u) = 0 ]; then bash nftparser_upload/install.sh; else sudo bash nftparser_upload/install.sh; fi'
if ($LASTEXITCODE) { throw 'Установка завершилась с ошибкой, смотри вывод выше.' }
Write-Host 'Готово. Отправь боту /start.'
