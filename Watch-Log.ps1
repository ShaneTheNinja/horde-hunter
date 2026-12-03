# Shows the Horde Hunter log live. Keeps following into the next day's log after midnight.
$dir = Join-Path $PSScriptRoot 'logs'
$current = $null
$shown = 0
Write-Host 'Watching Horde Hunter (Ctrl+C closes this view; the hunt keeps running).' -ForegroundColor Cyan
while ($true) {
    $file = Join-Path $dir ('hunter_{0:yyyy-MM-dd}.log' -f (Get-Date))
    if ($file -ne $current) {
        $current = $file
        $shown = 0
        if (Test-Path $file) { $shown = [Math]::Max(0, @(Get-Content $file).Count - 25) }
    }
    if (Test-Path $file) {
        $lines = @(Get-Content $file)
        for ($i = $shown; $i -lt $lines.Count; $i++) {
            $l = $lines[$i]
            $color = if ($l -match 'SUCCESS|\*\*\*|CREATED') { 'Green' }
                     elseif ($l -match 'Attempt') { 'Yellow' }
                     elseif ($l -match 'Error|failed|Stuck|locked -|Disconnected') { 'Red' }
                     elseif ($l -match 'Restart|Launch') { 'Cyan' }
                     else { 'Gray' }
            Write-Host $l -ForegroundColor $color
        }
        $shown = $lines.Count
    }
    Start-Sleep -Seconds 2
}
