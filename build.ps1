param([switch]$NoSign)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

$sdk = $env:ANDROID_SDK_ROOT
if (-not $sdk) { $sdk = $env:ANDROID_HOME }
if (-not $sdk) { $sdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$bt = Join-Path $sdk 'build-tools\33.0.2'
$androidJar = Join-Path $sdk 'platforms\android-33\android.jar'
if (-not (Test-Path $androidJar)) { throw "android.jar not found at $androidJar (set ANDROID_SDK_ROOT)" }

$out = Join-Path $root 'build\apk'
$dist = Join-Path $root 'dist'
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force -Path $out, "$out\gen", "$out\classes", "$out\dex", $dist | Out-Null

function Invoke-Native([string]$exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "FAILED ($LASTEXITCODE): $exe $($arguments -join ' ')" }
}

Write-Host '[1/7] aapt2 compile'
Invoke-Native "$bt\aapt2.exe" @('compile', '--dir', "$root\app\res", '-o', "$out\res.zip")

Write-Host '[2/7] aapt2 link'
Invoke-Native "$bt\aapt2.exe" @(
    'link', '-o', "$out\base.apk", '-I', $androidJar,
    '--manifest', "$root\app\AndroidManifest.xml",
    '--java', "$out\gen",
    '--min-sdk-version', '30', '--target-sdk-version', '33',
    '--version-code', '1', '--version-name', '1.0',
    '-A', "$root\app\assets",
    '--auto-add-overlay', "$out\res.zip")

Write-Host '[3/7] javac'
$srcs = @(Get-ChildItem "$root\app\java" -Recurse -Filter *.java | ForEach-Object FullName) +
        @(Get-ChildItem "$out\gen" -Recurse -Filter *.java | ForEach-Object FullName)
$argfile = "$out\javac.args"
($srcs | ForEach-Object { '"' + ($_ -replace '\\', '/') + '"' }) | Set-Content -Encoding ASCII $argfile
$lambdaStubs = Join-Path $bt 'core-lambda-stubs.jar'
Invoke-Native 'javac' @('-encoding', 'UTF-8', '-nowarn', '-source', '8', '-target', '8',
    '-bootclasspath', "$androidJar;$lambdaStubs", '-d', "$out\classes", "@$argfile")

Write-Host '[4/7] d8 (dex)'
Invoke-Native 'jar' @('cf', "$out\classes.jar", '-C', "$out\classes", '.')
Invoke-Native 'java' @('-cp', "$bt\lib\d8.jar", 'com.android.tools.r8.D8',
    '--min-api', '30', '--lib', $androidJar, '--output', "$out\dex", "$out\classes.jar")
if (-not (Test-Path "$out\dex\classes.dex")) { throw 'classes.dex was not produced' }

Write-Host '[5/7] pack classes.dex into apk'
& python "$root\tools\pack_apk.py" "$out\base.apk" "$out\dex\classes.dex" "$out\packed.apk"
if ($LASTEXITCODE -ne 0) { throw 'pack_apk.py failed' }

Write-Host '[6/7] zipalign'
Invoke-Native "$bt\zipalign.exe" @('-f', '-p', '4', "$out\packed.apk", "$out\aligned.apk")

if ($NoSign) {
    Copy-Item "$out\aligned.apk" "$dist\PhonePilot-unsigned.apk" -Force
    Write-Host "Unsigned APK: $dist\PhonePilot-unsigned.apk"
    exit 0
}

Write-Host '[7/7] sign'
$ks = Join-Path $root 'debug.keystore'
if (-not (Test-Path $ks)) {
    $keytool = Join-Path (Split-Path (Get-Command javac).Source) 'keytool.exe'
    Invoke-Native $keytool @('-genkeypair', '-keystore', $ks, '-alias', 'phonepilot', '-keyalg', 'RSA',
        '-keysize', '2048', '-validity', '10000', '-storepass', 'android', '-keypass', 'android', '-dname', 'CN=PhonePilot')
}
& "$bt\apksigner.bat" sign --ks $ks --ks-pass pass:android --key-pass pass:android --out "$dist\PhonePilot.apk" "$out\aligned.apk"
if ($LASTEXITCODE -ne 0) { throw 'apksigner sign failed' }
& "$bt\apksigner.bat" verify --print-certs "$dist\PhonePilot.apk"
if ($LASTEXITCODE -ne 0) { throw 'apksigner verify failed' }

$apk = Get-Item "$dist\PhonePilot.apk"
Write-Host ("APK: {0} ({1:N0} bytes)" -f $apk.FullName, $apk.Length)
