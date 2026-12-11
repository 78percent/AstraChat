$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $projectPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $projectPython)) {
        throw '缺少项目 Python 环境，请先完成项目依赖安装。'
    }
    & $projectPython -X utf8 scripts/check_runtime.py
    if ($LASTEXITCODE -ne 0) { throw '已有部署检查失败；保留数据，未启动容器。' }
    docker compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Compose 配置校验失败。' }
    docker compose up -d --no-deps astrbot
    if ($LASTEXITCODE -ne 0) { throw 'AstrBot 启动失败。' }
    Write-Host 'AstrBot：http://127.0.0.1:6185。请通过 AstraChat 管理个人微信账号。'
} finally {
    Pop-Location
}
