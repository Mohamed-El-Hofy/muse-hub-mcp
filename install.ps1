$ErrorActionPreference = "Stop"

Write-Host "[muse-hub] Creating Python virtual environment..."
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
.\.venv\Scripts\pip.exe install -e .

$chromePaths = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
)
$chromeFound = $chromePaths | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($chromeFound) {
    Write-Host "[muse-hub] Detected installed Google Chrome: $chromeFound"
} else {
    Write-Host "[muse-hub] Google Chrome not found. Installing Playwright Chromium..."
    .\.venv\Scripts\playwright.exe install chromium
}

Write-Host ""
Write-Host "[muse-hub] Ready! Try:"
Write-Host "  .\.venv\Scripts\muse-hub.exe account add acc1 --label 'Muse 1' --role 'Researcher'"
Write-Host "  .\.venv\Scripts\muse-hub.exe account login acc1"
Write-Host "  .\.venv\Scripts\muse-hub.exe serve --transport http --port 8765"
