# Start the Cloudflare quick-tunnel preview and point the Streamlit admin's
# "Site bán hàng" link at the public shop URL.
#
# Usage (from the project folder):  powershell -ExecutionPolicy Bypass -File deploy/preview-urls.ps1
# Quick-tunnel URLs change whenever a tunnel container restarts; run this again then.
# The script only writes PUBLIC_API_URL in .env and recreates admin-streamlit;
# the tunnel containers are left running so their URLs stay the same.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Get-TunnelUrl([string]$service) {
    for ($i = 0; $i -lt 40; $i++) {
        $url = docker compose logs $service 2>&1 |
            Select-String -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -AllMatches |
            ForEach-Object { $_.Matches.Value } | Select-Object -Last 1
        if ($url) { return $url }
        Start-Sleep -Seconds 3
    }
    throw "Không lấy được URL của $service; xem: docker compose logs $service"
}

docker compose --profile public-preview up -d public-preview-gateway cloudflared-preview cloudflared-admin-preview | Out-Null
$shop = Get-TunnelUrl "cloudflared-preview"
$admin = Get-TunnelUrl "cloudflared-admin-preview"

# Replace (or add) PUBLIC_API_URL in .env without touching any other line.
$envFile = Join-Path (Get-Location) ".env"
$lines = if (Test-Path $envFile) { [IO.File]::ReadAllLines($envFile) } else { @() }
$lines = @($lines | Where-Object { $_ -notmatch '^PUBLIC_API_URL=' }) + "PUBLIC_API_URL=$shop"
[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding $false))

docker compose up -d --no-deps --force-recreate admin-streamlit | Out-Null

Write-Host ""
Write-Host "Cửa hàng:          $shop/shop"
Write-Host "Admin Streamlit:   $admin"
Write-Host "Admin React (cũ):  $shop/login"
Write-Host "Dash analytics:    $shop/analytics/"
Write-Host "API:               $shop/api/health"
Write-Host ""
Write-Host "Chạy lại script này nếu container tunnel khởi động lại (URL sẽ đổi)."
Write-Host "Khi dừng preview, xoá dòng PUBLIC_API_URL trong .env để nút 'Site bán hàng' trỏ lại localhost."
