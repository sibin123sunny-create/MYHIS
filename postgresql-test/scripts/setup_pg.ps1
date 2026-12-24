# Finishes the PostgreSQL test setup. Passwords are typed here or made here, and never shown.
$ErrorActionPreference = 'Stop'
$b = New-Object byte[] 24
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
$pw = -join ($b | ForEach-Object { $_.ToString('x2') })
$env:HMS_TEST_PW = $pw
Write-Host 'First type the CURRENT postgres password (nothing shows while you type).'
& 'D:\PostgreSQL\19\bin\psql.exe' -X -q -h localhost -p 5432 -U postgres -d postgres -f (Join-Path $PSScriptRoot 'setup_pg.sql')
$code = $LASTEXITCODE
$env:HMS_TEST_PW = $null
if ($code -ne 0) { Write-Host 'Stopped: something above failed. Nothing was saved in the password file.' -ForegroundColor Red; exit 1 }
$dir = Join-Path $env:APPDATA 'postgresql'
$file = Join-Path $dir 'pgpass.conf'
New-Item -ItemType Directory -Force $dir | Out-Null
$keep = @()
if (Test-Path $file) { $keep = @(Get-Content $file | Where-Object { $_ -notlike 'localhost:5432:hms_test:hms_test_user:*' }) }
[IO.File]::WriteAllLines($file, [string[]]($keep + "localhost:5432:hms_test:hms_test_user:$pw"))
Write-Host 'Windows now asks for approval to restart the PostgreSQL service.'
Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -Command Restart-Service postgresql-x64-19'
Write-Host 'Finished. Tell Claude: done' -ForegroundColor Green
