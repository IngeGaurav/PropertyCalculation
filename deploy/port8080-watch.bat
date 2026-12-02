@echo off
rem Diagnostic only: records which process holds TCP port 8080 every 10 seconds for about 20 minutes.
rem Run it at Windows start-up (see the scheduled task command in the instructions) to catch the
rem program that blocks IenerzBackend after a reboot. Output: C:\portwatch\port8080.log
rem Uses ping for the delay because "timeout" fails when run from a non-interactive task.
if not exist C:\portwatch mkdir C:\portwatch
set /a n=0
:loop
echo ===== %date% %time% >> C:\portwatch\port8080.log
powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue; if(-not $c){'8080 free'} else {foreach($x in $c){$p=Get-CimInstance Win32_Process -Filter ('ProcessId='+$x.OwningProcess); 'PID '+$x.OwningProcess+' '+$p.Name+' '+$p.CommandLine}}" >> C:\portwatch\port8080.log
set /a n+=1
ping -n 11 127.0.0.1 >nul
if %n% LSS 120 goto loop
