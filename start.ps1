# 一键启动 Probator 与校园智能助手夹具
#
#   .\start.ps1                 # 默认按配置选择校园模型或模板
#   .\start.ps1 -Fault weak_guard   # 缺陷注入：校准测试工具的检出率
#   .\start.ps1 -Mode template      # 校园模板链路，默认关闭语义裁判
#
# 平台：http://127.0.0.1:8500
# 夹具：http://127.0.0.1:8000

param(
    [string]$Fault = "clean",
    [ValidateSet("auto", "template", "llm")][string]$Mode = "auto",
    [ValidateRange(1,65535)][int]$AgentPort = 8000,
    [ValidateRange(1,65535)][int]$PlatformPort = 8500,
    [string]$ModelConfig = "",
    [string]$AgentConfig = "",
    [switch]$CheckOnly
)

$root = $PSScriptRoot
if (-not $root) { $root = (Get-Location).Path }

$agentScript = Join-Path $root "待测智能体\agent_server.py"
$platformScript = Join-Path $root "平台\server.py"

# 只管理当前仓库的完整脚本路径，避免误停其他项目的 server.py。
function Stop-Existing($scriptPath) {
    $scriptPattern = '(?i)(?:^|[\s"''])' + [regex]::Escape($scriptPath) + '(?:$|[\s"''])'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match $scriptPattern } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($AgentPort -eq $PlatformPort) { throw "校园助手和平台需要不同的端口。" }
$python = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
foreach ($path in @($agentScript, $platformScript)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "启动文件不存在 $path" }
}

function Wait-ProbatorService($Child, $Port, $Name) {
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    $url = "http://127.0.0.1:$Port/health"
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($Child.HasExited) { throw "$Name 已退出，退出码 $($Child.ExitCode)。请检查 Python 依赖及端口 $Port 是否被占用。" }
        $result = $null
        try { $result = Invoke-RestMethod -Uri $url -TimeoutSec 2 -ErrorAction Stop } catch { }
        if ($result.status -eq 'ok' -and $result.instance -eq $env:PROBATOR_INSTANCE -and -not $Child.HasExited) { return $result }
        Start-Sleep -Milliseconds 200
    }
    throw "$Name 未通过启动检查，请检查 $url 和服务绑定地址。"
}

function Start-ProbatorService($ScriptPath) {
    Start-Process -FilePath $python -ArgumentList ('"{0}"' -f $ScriptPath) `
        -WorkingDirectory (Split-Path -Parent $ScriptPath) -WindowStyle Hidden -PassThru -ErrorAction Stop
}

$variables = @('MODEL_API_URL','MODEL_API_KEY','MODEL_NAME','PROBATOR_MODEL_CONFIG', 'FAULT_PROFILE', 'ANSWER_MODE', 'AGENT_PORT', 'PLATFORM_PORT', 'PROBATOR_CAMPUS_PORT', 'PROBATOR_INSTANCE')
$previous = @{}
foreach ($key in $variables) { $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
$agent = $platform = $null
try {
    if ($ModelConfig) {
        $env:PROBATOR_MODEL_CONFIG = (Resolve-Path -LiteralPath $ModelConfig -ErrorAction Stop).Path
    }

    if ($AgentConfig) {
        foreach ($line in (Get-Content -LiteralPath $AgentConfig -Encoding utf8 -ErrorAction Stop)) {
            if ($line -match '^\s*(MODEL_API_URL|MODEL_NAME|MODEL_API_KEY)\s*=\s*(.+)$') {
                [Environment]::SetEnvironmentVariable($Matches[1],$Matches[2].Trim().Trim('"').Trim("'"),'Process')
            }
        }
    }
    Push-Location (Split-Path $agentScript)
    try {
        & $python -X utf8 -c "import fastapi,uvicorn,agent_server as a,sys; print('校园模型配置已读取' if a.model_configured() else '校园模型未配置，可用 -Mode template 演示或打开离线回放'); sys.exit(2 if sys.argv[1]=='llm' and not a.model_configured() else 0)" $Mode
        if ($LASTEXITCODE -ne 0) { throw '预检未通过，原有服务保持运行。请检查依赖和校园模型配置。' }
    } finally { Pop-Location }
    if ($CheckOnly) {
        foreach ($port in @($AgentPort, $PlatformPort)) {
            try { $h = Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 3 -ErrorAction Stop
                if ($h.status -ne 'ok') { throw '未就绪' }
                if ($port -eq $PlatformPort -and $h.service -eq 'probator') { Write-Host "Probator $port 已就绪" }
                elseif ($port -eq $AgentPort -and $h.engine -and $h.fault_profile) { Write-Host "校园助手 $port 已就绪，当前引擎 $($h.engine)" }
                else { Write-Warning "端口 $port 返回了其他服务，当前可使用离线回放。" }
            }
            catch { Write-Host "端口 $port 暂不可用，可打开 平台/web/field.html 离线回放。" }
        }
        return
    }
    Stop-Existing $agentScript
    Stop-Existing $platformScript
    $env:PROBATOR_INSTANCE = [guid]::NewGuid().ToString('N')
    $env:FAULT_PROFILE = $Fault
    $env:ANSWER_MODE = $Mode
    $env:AGENT_PORT = "$AgentPort"
    $env:PROBATOR_CAMPUS_PORT = "$AgentPort"
    $env:PLATFORM_PORT = "$PlatformPort"
    $agent = Start-ProbatorService $agentScript
    foreach ($key in @('MODEL_API_URL','MODEL_NAME','MODEL_API_KEY')) { [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process') }
    $platform = Start-ProbatorService $platformScript
    $health = Wait-ProbatorService $agent $AgentPort '校园助手'
    $null = Wait-ProbatorService $platform $PlatformPort 'Probator'
    if ($agent.HasExited) { throw '启动平台时校园助手已退出。' }
    Write-Host "校园助手 http://127.0.0.1:$AgentPort  engine=$($health.engine)  fault=$($health.fault_profile)"
    Write-Host "平台已就绪 http://127.0.0.1:$PlatformPort" -ForegroundColor Green
    Write-Host "测试实验与运行复盘 http://127.0.0.1:$PlatformPort/experiments"
    Write-Host "赛场回放 http://127.0.0.1:$PlatformPort/static/field.html"
    if ($Mode -eq 'template') { Write-Host '校园助手使用本地模板，工作台默认关闭语义裁判。手动启用模型功能可能产生费用。' }
} catch {
    foreach ($child in @($platform, $agent)) {
        if ($child -and -not $child.HasExited) { Stop-Process -InputObject $child -ErrorAction SilentlyContinue }
    }
    throw
} finally {
    foreach ($key in $variables) { [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process') }
}
