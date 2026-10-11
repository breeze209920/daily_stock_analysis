param(
    [string]$OutDir = "data\online_smoke_20260928",
    [string]$Codes = "002631,601579",
    [int]$AccountId = 3,
    [string]$LunchTime = "11:35",
    [string]$CloseTime = "15:01",
    [switch]$SkipLunch,
    [switch]$SkipClose
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "..\.tools\dsa-venv\Scripts\python.exe"
$runner = Join-Path $PSScriptRoot "online_quant_smoke_stage.py"
$resolvedOut = Join-Path $root $OutDir
$stage2 = Join-Path $resolvedOut "stage2"
$stage3 = Join-Path $resolvedOut "stage3"
New-Item -ItemType Directory -Force -Path $stage2, $stage3 | Out-Null

function Wait-Until([datetime]$Target) {
    while ((Get-Date) -lt $Target) {
        $remaining = [Math]::Max(1, [int](($Target - (Get-Date)).TotalSeconds))
        Start-Sleep -Seconds ([Math]::Min($remaining, 300))
    }
}

$today = (Get-Date).Date
$lunchTarget = [datetime]::ParseExact(
    "$($today.ToString('yyyy-MM-dd')) $LunchTime",
    "yyyy-MM-dd HH:mm",
    [Globalization.CultureInfo]::InvariantCulture
)
$closeTarget = [datetime]::ParseExact(
    "$($today.ToString('yyyy-MM-dd')) $CloseTime",
    "yyyy-MM-dd HH:mm",
    [Globalization.CultureInfo]::InvariantCulture
)

if (-not $SkipLunch) {
    Wait-Until $lunchTarget
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $python $runner --stage lunch --out-dir $resolvedOut --codes $Codes `
        --analysis-mode all --account-id $AccountId 2>&1 |
        Tee-Object -FilePath (Join-Path $stage2 "runner.log")
    $ErrorActionPreference = $previousErrorAction
}

if (-not $SkipClose) {
    Wait-Until $closeTarget
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $python $runner --stage close --out-dir $resolvedOut --codes $Codes `
        --analysis-mode all --account-id $AccountId 2>&1 |
        Tee-Object -FilePath (Join-Path $stage3 "runner.log")
    $ErrorActionPreference = $previousErrorAction
}
