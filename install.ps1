[CmdletBinding()]
param([string]$GameDir, [string]$ProfileDir, [switch]$SkipPython)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.runtime'
[void](New-Item -ItemType Directory -Force -Path $runtime)
$principal = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls $runtime /inheritance:r /grant:r ("*" + $principal + ':(OI)(CI)F') '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE) { throw 'Could not protect the private runtime.' }
if (!$GameDir) {
    $steam = (Get-ItemProperty 'HKCU:/Software/Valve/Steam').SteamPath
    $libraries = @($steam) + @(Get-Content (Join-Path $steam 'steamapps/libraryfolders.vdf') | ForEach-Object {
        if ($_ -match '^\s*"path"\s+"([^"]+)"') { $Matches[1].Replace('\\','\') }
    })
    $GameDir = $libraries | ForEach-Object { Join-Path $_ 'steamapps/common/Cultist Simulator' } |
        Where-Object { Test-Path (Join-Path $_ 'cultistsimulator.exe') } | Select-Object -First 1
}
if (!$ProfileDir) { $ProfileDir = Join-Path $env:USERPROFILE 'AppData/LocalLow/Weather Factory/Cultist Simulator' }
$managed = (Resolve-Path (Join-Path $GameDir 'cultistsimulator_Data/Managed')).Path
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$binary = Join-Path $runtime 'CultistMCP.dll'
$assemblies = 'mscorlib','System','System.Core','netstandard','Newtonsoft.Json','SecretHistories.Main','SecretHistories.Interfaces','SecretHistories.Enums','SecretHistories.Constants','UnityEngine','UnityEngine.CoreModule','UnityEngine.UIModule','UnityEngine.UI','Unity.InputSystem','Unity.TextMeshPro','UnityEngine.ScreenCaptureModule','UnityEngine.ImageConversionModule','UnityEngine.TextRenderingModule'
$refs = @($assemblies + 'UnityEngine.IMGUIModule' + 'com.rlabrecque.steamworks.net') | ForEach-Object { '/reference:' + (Join-Path $managed ($_ + '.dll')) }
$sources = @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'mod') -Filter '*.cs' -File | ForEach-Object FullName)
& $compiler /nologo /noconfig /nostdlib /target:library /codepage:65001 /optimize+ "/out:$binary" @refs @sources
if ($LASTEXITCODE) { throw 'Mod compilation failed.' }
if (!$SkipPython) {
    $venv = Join-Path $runtime 'venv'
    $python = Join-Path $venv 'Scripts/python.exe'
    if (!(Test-Path $python)) { & python -m venv $venv; if ($LASTEXITCODE) { throw 'venv creation failed.' } }
    & $python -m pip install --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE) { throw 'MCP SDK installation failed.' }
}
$mods = Join-Path $ProfileDir 'mods'
$gateId = 'Ghirbi'
$workshop = Join-Path (Split-Path (Split-Path $GameDir)) 'workshop/content/718670/2901287611/synopsis.json'
if (Test-Path -LiteralPath $workshop) { $gateId = '2901287611' }
elseif (!(Test-Path -LiteralPath (Join-Path $mods 'Ghirbi/synopsis.json'))) {
    $zip = Join-Path $runtime 'Ghirbi.zip'
    if (!(Test-Path $zip)) {
        Invoke-WebRequest -UseBasicParsing 'https://www.dropbox.com/s/dt7yesst1hvkiy3/Ghirbi.zip?dl=1' -OutFile $zip
    }
    if ((Get-FileHash $zip).Hash -ne '222273A5473A8B486612AD3514AC594421F7AA0F1AF71A92BFB5D98BC144FE33') {
        throw 'The official GHIRBI download differs from the reviewed archive.'
    }
    $unpack = Join-Path $runtime 'ghirbi-package'
    Expand-Archive -LiteralPath $zip -DestinationPath $unpack -Force
    [void](New-Item -ItemType Directory -Force -Path $mods)
    if (Test-Path -LiteralPath (Join-Path $mods 'Ghirbi')) { throw 'Existing incomplete Ghirbi folder; inspect it before installing.' }
    Copy-Item -LiteralPath (Join-Path $unpack 'Ghirbi') -Destination $mods -Recurse
}
$mod = Join-Path $mods 'CultistMCP'
$manifest = Join-Path $mod 'synopsis.json'
$sourceManifest = Join-Path $PSScriptRoot 'mod/synopsis.json'
# Hash the same UTF-8/LF representation on both sides of a Windows checkout.
function Get-CultistManifestHash([string]$Path) {
    $text = [IO.File]::ReadAllText($Path).Replace("`r`n", "`n")
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))
        return [BitConverter]::ToString($hash).Replace('-', '')
    } finally {
        $sha.Dispose()
    }
}

$previousManifests = @('447719019338306E7E5D11D2C4F81AB94ACA485C5EC01BBBB168077A7C40E3CD',
                       '5A8C63173CB46580794BCAFA26A2F17436D0B8A6231E962AC19489C6D1034B91',
                       '76E548E8F63D722F72A00AC76548B0B7CE3C79B95737C4A7D38FEA85782C7509',
                       '0EAB2A8543CBCFC1272A51E6317A39F7E7AA5391F0DE634AE941D9076448A114',
                       '191853F32D82267AA0FDF10560C6E714BCFAD7C4738F18BF3CEA25CC0C94909A',
                       '3CD57F653E03D1F4C9654C26B6759E8995C8A9FDD510339642DC5D0619F78625',
                       '8981F65422BB676898B04509F10E26BDB9EED9FC4CE520AD10F0F693D851456E',
                       'C8AD12C5285E66780EFA9F04F5F629C9AEAEAC9501053F229393D63DF5014E8D',
                       'AF7A1D099D501E0B05033BDD67DDEDA8E5277713E53F8F5C73879C87060C6B0E')
if (Test-Path -LiteralPath $mod) {
    $acceptedManifests = $previousManifests + (Get-CultistManifestHash $sourceManifest)
    if (!(Test-Path -LiteralPath $manifest -PathType Leaf) -or
        $acceptedManifests -notcontains (Get-CultistManifestHash $manifest)) {
        throw 'Unrecognized CultistMCP installation; existing files were preserved.'
    }
}
[void](New-Item -ItemType Directory -Force -Path (Join-Path $mod 'dll'))
Copy-Item -LiteralPath $binary -Destination (Join-Path $mod 'dll/CultistMCP.dll')
Copy-Item -LiteralPath $sourceManifest -Destination $manifest
$keyfile = Join-Path $mod 'bridge.key'
if (!(Test-Path -LiteralPath $keyfile)) {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [IO.File]::WriteAllText($keyfile, [BitConverter]::ToString($bytes).Replace('-',''))
}
$list = Join-Path $ProfileDir 'mods.txt'
$httpKey = Join-Path $runtime 'mcp.key'
if (!(Test-Path -LiteralPath $httpKey)) {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    [IO.File]::WriteAllText($httpKey, [BitConverter]::ToString($bytes).Replace('-',''))
}
$old = if (Test-Path $list) { [IO.File]::ReadAllText($list) } else { '' }
$ids = @($old -split '\r?\n' | Where-Object { $_ })
foreach ($id in @($gateId,'CultistMCP')) { if ($ids -cnotcontains $id) { $ids += $id } }
# The game splits on LF and treats a trailing CR as part of the mod ID.
$text = ($ids -join "`n") + "`n"
if ($text -cne $old) { [IO.File]::WriteAllText($list, $text, (New-Object Text.UTF8Encoding($false))) }
[IO.File]::WriteAllText((Join-Path $runtime 'game-dir'), (Resolve-Path $GameDir).Path)
Write-Output 'Cultist MCP installed. Launch the game with Steam running.'
