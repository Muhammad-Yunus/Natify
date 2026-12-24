param(
    [switch]$Check,
    [switch]$Install,
    [switch]$Yes,
    [string]$LogPath
)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$installer = Join-Path $root 'install.py'
if (-not $LogPath) { $LogPath = Join-Path $root 'install.log' }

function Write-Log {
    param(
        [string]$Level,
        [string]$Message
    )
    $line = '{0} {1,-7} {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    $encoding = New-Object System.Text.UTF8Encoding($false)
    $written = $false
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        try {
            $dir = Split-Path -Parent $LogPath
            if ($dir -and -not (Test-Path -LiteralPath $dir)) {
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
            }
            [System.IO.File]::AppendAllText($LogPath, $line + [Environment]::NewLine, $encoding)
            $written = $true
            break
        } catch {
            if ($attempt -lt 5) { Start-Sleep -Milliseconds (100 * $attempt) }
        }
    }
    if (-not $written) {
        try {
            $fallback = $LogPath + '.ps'
            [System.IO.File]::AppendAllText($fallback, $line + [Environment]::NewLine, $encoding)
        } catch {
            # Never fail the installer because logging failed.
        }
    }
    if ($Level -ne 'DEBUG') { Write-Host $Message }
}

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Get-PythonVersionInfo {
    param([string]$Exe)
    if (-not $Exe) { return $null }
    if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
        Write-Log 'DEBUG' "Python candidate not a file: $Exe"
        return $null
    }
    try {
        $out = & $Exe --version 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            Write-Log 'DEBUG' "Python candidate rejected (exit $LASTEXITCODE): $Exe"
            return $null
        }
        if ($out -match 'Python\s+(\d+)\.(\d+)') {
            $major = [int]$Matches[1]
            $minor = [int]$Matches[2]
            if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10)) {
                return $out.Trim()
            }
            Write-Log 'DEBUG' "Python candidate rejected (too old: $($out.Trim())): $Exe"
            return $null
        }
        Write-Log 'DEBUG' "Python candidate rejected (unexpected output: $($out.Trim())): $Exe"
        return $null
    } catch {
        Write-Log 'DEBUG' "Python candidate rejected (error: $($_.Exception.Message)): $Exe"
        return $null
    }
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($name in @('python', 'python3', 'py')) {
        $commands = Get-Command $name -All -ErrorAction SilentlyContinue
        foreach ($cmd in @($commands)) {
            if ($cmd -and $cmd.Source) { $candidates.Add([string]$cmd.Source) }
        }
    }
    $roots = @(
        "$env:LOCALAPPDATA\Programs\Python",
        "$env:ProgramFiles\Python",
        "${env:ProgramFiles(x86)}\Python",
        'C:\Python'
    )
    foreach ($base in $roots) {
        if ($base -and (Test-Path -LiteralPath $base)) {
            $found = Get-ChildItem -LiteralPath $base -Filter 'python.exe' -Recurse -Depth 2 -ErrorAction SilentlyContinue
            foreach ($file in @($found)) {
                if ($file) { $candidates.Add($file.FullName) }
            }
        }
    }
    $seen = @{}
    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        $key = $candidate.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $version = Get-PythonVersionInfo -Exe $candidate
        if ($version) {
            Write-Log 'DEBUG' "Python candidate accepted: $candidate ($version)"
            return $candidate
        }
    }
    return $null
}

function Invoke-WingetInstall {
    param(
        [string]$PackageId,
        [string]$Label
    )
    $winget = Get-Command winget -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $winget) {
        Write-Log 'ERROR' 'winget not found.'
        return $false
    }
    $wingetArgs = @(
        'install', '-e', '--id', $PackageId,
        '--accept-package-agreements', '--accept-source-agreements'
    )
    Write-Log 'INFO' ('winget command: winget ' + ($wingetArgs -join ' '))
    if (-not $Yes) {
        $answer = Read-Host 'Run this command? [y/N]'
        if (-not $answer) { $answer = 'N' }
        Write-Log 'INFO' "Confirmation: $answer"
        if ($answer.Trim().ToLowerInvariant() -notin @('y', 'yes')) {
            Write-Log 'WARNING' 'Installation declined by user.'
            return $false
        }
    }
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $winget.Source @wingetArgs 2>&1 | ForEach-Object {
            $text = [string]$_
            if ($text.Trim()) { Write-Log 'INFO' ('[winget] ' + $text) }
        }
        $code = $LASTEXITCODE
    } catch {
        Write-Log 'ERROR' ('winget failed to run: ' + $_.Exception.Message)
        $ErrorActionPreference = $previous
        $timer.Stop()
        return $false
    }
    $ErrorActionPreference = $previous
    $timer.Stop()
    Write-Log 'INFO' ("winget exited with code $code in {0:n1}s" -f $timer.Elapsed.TotalSeconds)
    if ($code -ne 0) { return $false }
    if ($Label) { Write-Log 'INFO' "$Label install command completed; re-detecting..." }
    return $true
}

function Read-PythonPath {
    $raw = Read-Host 'Path to python.exe'
    if (-not $raw) {
        Write-Log 'WARNING' 'No path entered.'
        return $null
    }
    $raw = $raw.Trim().Trim('"').Trim("'")
    $version = Get-PythonVersionInfo -Exe $raw
    if ($version) {
        Write-Log 'INFO' "Using Python: $raw ($version)"
        return $raw
    }
    Write-Log 'ERROR' "That path is not a Python 3.10+ executable: $raw"
    return $null
}

function Invoke-Main {
    if ($Check -and $Install) {
        Write-Log 'ERROR' '-Check and -Install cannot be combined.'
        return 2
    }
    if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) {
        Write-Log 'ERROR' "install.py not found: $installer"
        return 2
    }

    $python = Find-Python
    while (-not $python) {
        Write-Log 'WARNING' 'Python 3.10+ was not found.'
        $winget = Get-Command winget -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($winget) {
            Write-Log 'INFO' '  1) Install Python 3.12 with winget'
            Write-Log 'INFO' '  2) Point to an existing python.exe'
            Write-Log 'INFO' '  3) Exit'
            $choice = Read-Host 'Choose [3]'
            if (-not $choice) { $choice = '3' }
            Write-Log 'INFO' "Choice: $choice"
            if ($choice -eq '1') {
                [void](Invoke-WingetInstall -PackageId 'Python.Python.3.12' -Label 'Python 3.12')
                $python = Find-Python
                if (-not $python) { Write-Log 'WARNING' 'Python still not detected. Restart the terminal or choose option 2.' }
            } elseif ($choice -eq '2') {
                $python = Read-PythonPath
            } elseif ($choice -eq '3') {
                return 1
            } else {
                Write-Log 'WARNING' "Unknown choice: $choice"
            }
        } else {
            Write-Log 'INFO' 'winget not found; install Python 3.10+ manually or point to an existing python.exe.'
            Write-Log 'INFO' '  1) Point to an existing python.exe'
            Write-Log 'INFO' '  2) Exit'
            $choice = Read-Host 'Choose [2]'
            if (-not $choice) { $choice = '2' }
            Write-Log 'INFO' "Choice: $choice"
            if ($choice -eq '1') {
                $python = Read-PythonPath
            } elseif ($choice -eq '2') {
                return 1
            } else {
                Write-Log 'WARNING' "Unknown choice: $choice"
            }
        }
    }
    Write-Log 'INFO' "Using Python: $python"

    $forward = @()
    if ($Check) { $forward += '--check' }
    if ($Install) { $forward += '--install' }
    if ($Yes) { $forward += '--yes' }
    $forward += @('--log', $LogPath)
    Write-Log 'INFO' ("Running: `"$python`" `"$installer`" " + ($forward -join ' '))

    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $python $installer @forward 2>&1 | ForEach-Object { Write-Host ([string]$_) }
    $code = $LASTEXITCODE
    $ErrorActionPreference = $previous
    if ($null -eq $code) { $code = 1 }
    Write-Log 'INFO' "install.py exited with code $code"
    return [int]$code
}

$elevated = ''
if (Test-IsAdmin) { $elevated = ' (elevated)' }

Write-Log 'INFO' '============================================================'
Write-Log 'INFO' 'Natify installer bootstrap (PowerShell)'
Write-Log 'INFO' ('Started:    ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Write-Log 'INFO' ('PowerShell: ' + $PSVersionTable.PSVersion.ToString())
Write-Log 'INFO' ('Platform:   ' + [System.Environment]::OSVersion.VersionString)
Write-Log 'INFO' ('User:       ' + [System.Security.Principal.WindowsIdentity]::GetCurrent().Name + $elevated)
Write-Log 'INFO' ('Cwd:        ' + (Get-Location).Path)
Write-Log 'INFO' ("Args:       -Check=$Check -Install=$Install -Yes=$Yes -LogPath=$LogPath")
Write-Log 'INFO' ('Log file:   ' + $LogPath)

$exitCode = 1
try {
    $result = @(Invoke-Main)
    if ($result.Count -gt 0) {
        $exitCode = [int]$result[$result.Count - 1]
    } else {
        $exitCode = 1
    }
} catch {
    Write-Log 'ERROR' ('Unexpected error: ' + $_.Exception.Message)
    Write-Log 'ERROR' ($_.ScriptStackTrace)
    $exitCode = 1
}
Write-Log 'INFO' ('Finished:   ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' exit=' + $exitCode)
exit $exitCode
