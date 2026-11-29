# 관리자 비밀번호를 새 난수로 바꾸고 모든 관리자 로그인을 끊는다.
# 사용법: 서버 창을 닫은 뒤  powershell -ExecutionPolicy Bypass -File .\backend\reset-admin-password.ps1
# 새 비밀번호는 화면에 출력하지 않고, 본인 계정만 읽을 수 있는 파일에 저장한다.
$ErrorActionPreference = 'Stop'
$backend = $PSScriptRoot
$exe = Join-Path $backend 'build\campus_server.exe'
$database = Join-Path $backend 'data\campus.sqlite3'
$privateFolder = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'CampusRunner'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$credentialFile = Join-Path $privateFolder "admin-account-$stamp.txt"

if (-not (Test-Path -LiteralPath $exe)) { & (Join-Path $backend 'build.ps1') }
if (-not (Test-Path -LiteralPath $database)) { throw "데이터베이스가 없어요: $database" }
New-Item -ItemType Directory -Force -Path $privateFolder | Out-Null

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$acl = [System.Security.AccessControl.FileSecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
foreach ($sid in @($identity, [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18'))) {
    $acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', 'Allow'))
}
$bytes = New-Object byte[] 24
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$password = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')

# 비밀 파일을 먼저 만들고 권한을 잠근 뒤 DB를 바꾼다. 실패하면 파일을 지운다.
$file = [IO.File]::Open($credentialFile, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
$file.Dispose()
$changed = $false
try {
    Set-Acl -LiteralPath $credentialFile -AclObject $acl
    [IO.File]::WriteAllText($credentialFile, "Username: admin`r`nPassword: $password`r`n", [Text.Encoding]::ASCII)
    $password | & $exe --reset-admin-password $database admin
    if ($LASTEXITCODE -ne 0) { throw "관리자 비밀번호를 바꾸지 못했어요 (exit code $LASTEXITCODE)." }
    $changed = $true
} finally {
    if (-not $changed) { Remove-Item -LiteralPath $credentialFile -ErrorAction SilentlyContinue }
}
Write-Host "새 관리자 계정 정보: $credentialFile"
Write-Host '이 파일은 다른 사람과 공유하지 마세요. 이전 비밀번호와 로그인은 더 이상 쓸 수 없어요.'
