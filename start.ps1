$ErrorActionPreference = 'Stop'
$workbenchRoot = $PSScriptRoot
$pythonRuntime = Join-Path (Split-Path $workbenchRoot -Parent) '软著交付整理_20261029\Aeromag_Simulation_Handoff_20261029_v2\runtime\python\python.exe'
if (-not (Test-Path -LiteralPath $pythonRuntime)) { throw '未找到交付包 Python 运行时。' }
$workspacePath = Join-Path $workbenchRoot 'user_workspace'
[System.IO.Directory]::CreateDirectory($workspacePath) | Out-Null
$hash = [System.Security.Cryptography.SHA256]::Create()
try {
    $workspaceId = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($workspacePath.ToLowerInvariant()))).Replace('-','').ToLowerInvariant()
} finally { $hash.Dispose() }
function Get-MagneticWorkbenchState {
    try {
        $reply = Invoke-RestMethod -Uri 'http://127.0.0.1:8766/api/bench' -TimeoutSec 4
    } catch { return 'offline' }
    if ($reply.build -eq '20261218-r23' -and $reply.workspace_id -eq $workspaceId) { return 'ready' }
    return 'different'
}
try { & (Join-Path $workbenchRoot 'prune_qa.ps1') } catch { Write-Warning $_.Exception.Message }
$state = Get-MagneticWorkbenchState
if ($state -eq 'different') { throw '8766 端口正在运行其他版本或工作区，请先确认已有任务状态。' }
if ($state -eq 'offline') {
    $env:OPENBLAS_NUM_THREADS='2'
    $env:NUMBA_NUM_THREADS='4'
    $env:MKL_NUM_THREADS='2'
    $env:OMP_NUM_THREADS='2'
    $env:AEROMAG_WORKSPACE = $workspacePath
    $serverPath = Join-Path $workbenchRoot 'server.py'
    Start-Process -FilePath $pythonRuntime -ArgumentList @('-B', ('"' + $serverPath + '"'), '8766') -WorkingDirectory $workbenchRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $workspacePath 'server.log') -RedirectStandardError (Join-Path $workspacePath 'server-errors.log')
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        $state = Get-MagneticWorkbenchState
        if ($state -eq 'ready') { break }
        Start-Sleep -Milliseconds 300
    }
    if ($state -ne 'ready') { throw '未能确认新版工作台启动，请查看 user_workspace 中的 server-errors.log。' }
}
Write-Output 'http://127.0.0.1:8766/'
