<#
  Установка и запуск DgxChat на подключённом телефоне Huawei строго для основного пользователя (0).
  Обычный Run из IDE ставит приложение и во второе пользовательское пространство (Private Space),
  из-за чего Huawei открывает AppGallery и окно Run зависает.

  Использование (после Project -> Build для Android64):
    powershell -File tools\deploy-phone.ps1            # установить и запустить
    powershell -File tools\deploy-phone.ps1 -Log       # ещё и показывать логи приложения (Ctrl+C — выход)
#>
param(
    [string]$Apk = (Join-Path $PSScriptRoot '..\Android64\Debug\DgxChat\bin\DgxChat.apk'),
    [string]$Package = 'com.dgxchat.app',
    [string]$Activity = 'com.embarcadero.firemonkey.FMXNativeActivity',
    [switch]$Log
)
$ErrorActionPreference = 'Stop'

$adb = Get-ChildItem 'C:\Users\Public\Documents\Embarcadero\Studio\*\CatalogRepository\AndroidSDK-*\platform-tools\adb.exe' |
    Sort-Object FullName | Select-Object -Last 1 -ExpandProperty FullName
if (-not $adb) { throw 'adb.exe из Android SDK Delphi не найден' }
if (-not (Test-Path -LiteralPath $Apk)) { throw "APK не найден: $Apk. Сначала Project -> Build (Android64)." }

$devices = @(& $adb devices | Select-Object -Skip 1 | Where-Object { $_ -match '\tdevice$' })
if ($devices.Count -ne 1) { throw "Нужен ровно один подключённый телефон, сейчас: $($devices.Count)" }

"APK: $((Resolve-Path $Apk).Path) ($([math]::Round((Get-Item $Apk).Length / 1MB, 1)) МБ)"
& $adb install --user 0 -r $Apk
if ($LASTEXITCODE -ne 0) { throw 'Установка не удалась' }

& $adb logcat -c
& $adb shell am start --user 0 -n "$Package/$Activity"
"Запущено. pid: $(& $adb shell pidof $Package)"

if ($Log) {
    & $adb logcat -v time | Select-String -Pattern 'DgxChat|dgxchat|AndroidRuntime|FATAL|Delphi'
}
