# Makes the test database again, with the sorting rules of phase 57d-2. It holds no data worth keeping. The HIS database isn't touched.
Write-Host 'Type the postgres password (nothing shows while you type).'
& 'D:\PostgreSQL\19\bin\psql.exe' -X -q -h localhost -p 5432 -U postgres -d postgres -f (Join-Path $PSScriptRoot 'test_database.sql')
if ($LASTEXITCODE -ne 0) { Write-Host 'Stopped: something above failed.' -ForegroundColor Red; exit 1 }
Write-Host 'Finished. Tell Claude: done' -ForegroundColor Green
