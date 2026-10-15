<#
  Установка и запуск DgxChat на подключённом телефоне Huawei строго для основного пользователя (0).
  Обычный Run из IDE ставит приложение и во второе пользовательское пространство (Private Space),
  из-за чего Huawei открывает AppGallery и окно Run зависает.

  Использование (после Project -> Build для Android64):
    powershell -File tools\deploy-phone.ps1            # самый свежий APK из Release или Debug
    powershell -File tools\deploy-phone.ps1 -Apk путь  # конкретный APK
    powershell -File tools\deploy-phone.ps1 -Log       # ещё и логи приложения (Ctrl+C — выход)
#>
param(
    [string]$Apk = '',
    [string]$Package = 'com.dgxchat.app',
    [string]$Activity = 'com.embarcadero.firemonkey.FMXNativeActivity',
    [switch]$Log
)
$ErrorActionPreference = 'Stop'

# Без -Apk берём самый свежий APK из Release или Debug
if (-not $Apk) {
    $found = Get-ChildItem (Join-Path $PSScriptRoot '..\Android64\*\DgxChat\bin\DgxChat.apk') -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime | Select-Object -Last 1
    if ($found) { $Apk = $found.FullName }
}

$adb = Get-ChildItem 'C:\Users\Public\Documents\Embarcadero\Studio\*\CatalogRepository\AndroidSDK-*\platform-tools\adb.exe' |
    Sort-Object FullName | Select-Object -Last 1 -ExpandProperty FullName
if (-not $adb) { throw 'adb.exe из Android SDK Delphi не найден' }
if (-not $Apk -or -not (Test-Path -LiteralPath $Apk)) {
    throw "APK не найден (искал Android64\*\DgxChat\bin\DgxChat.apk). Сначала Project -> Build (Android64)."
}

$devices = @(& $adb devices | Select-Object -Skip 1 | Where-Object { $_ -match '\tdevice$' })
if ($devices.Count -ne 1) { throw "Нужен ровно один подключённый телефон, сейчас: $($devices.Count)" }

"APK: $((Resolve-Path $Apk).Path) ($([math]::Round((Get-Item $Apk).Length / 1MB, 1)) МБ)"
# В Windows PowerShell 5.1 stderr нативной команды при 'Stop' обрывает скрипт — на время установки отключаем
$ErrorActionPreference = 'Continue'
$result = & $adb install --user 0 -r $Apk 2>&1 | ForEach-Object { $_.ToString() }
$ErrorActionPreference = 'Stop'
$result
if (($result -join ' ') -notmatch 'Success') {
    if (($result -join ' ') -match 'UPDATE_INCOMPATIBLE|signatures do not match') {
        throw "Подпись не совпадает с установленной версией. Удалите её командой: adb uninstall $Package (данные приложения пропадут), и повторите."
    }
    throw 'Установка не удалась'
}

& $adb logcat -c
& $adb shell am start --user 0 -n "$Package/$Activity"
"Запущено. pid: $(& $adb shell pidof $Package)"

if ($Log) {
    & $adb logcat -v time | Select-String -Pattern 'DgxChat|dgxchat|AndroidRuntime|FATAL|Delphi'
}
