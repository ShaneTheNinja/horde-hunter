# Registers a Windows scheduled task that runs Horde Hunter every night.
#   .\Install-NightlyTask.ps1                       -> 11:00 PM until 9:00 AM
#   .\Install-NightlyTask.ps1 -Start 22:00 -Until 10:00
#   .\Install-NightlyTask.ps1 -Remove               -> deletes the task
param(
    [string]$Start = '23:00',
    [string]$Until = '09:00',
    [switch]$Remove
)
$name = 'WoW Forever Horde Hunter'
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed scheduled task '$name'."
    return
}

$cmd = Join-Path $PSScriptRoot 'Start-HordeHunter.cmd'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"`"$cmd`" --until $Until`"" -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $Start
# Runs on your desktop (it needs to see and click the game), only while you're signed in.
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 14) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
$t = Get-ScheduledTask -TaskName $name
Write-Output "Scheduled '$name': every day at $Start, stops at $Until. Next run: $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"
