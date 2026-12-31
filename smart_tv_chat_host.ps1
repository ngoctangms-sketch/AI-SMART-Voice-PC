param([switch]$SelfTest)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
try {
    $native = Join-Path $PSScriptRoot 'smart_tv_chat_native.cs'
    $framework = [System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    $references = @(
        (Join-Path $framework 'WPF\UIAutomationClient.dll'),
        (Join-Path $framework 'WPF\UIAutomationTypes.dll'),
        (Join-Path $framework 'WPF\WindowsBase.dll'),
        (Join-Path $framework 'System.Web.Extensions.dll')
    )
    Add-Type -Path $native -ReferencedAssemblies $references -ErrorAction Stop
    if ($SelfTest) {
        [Console]::Out.Write([MeoMeoChatNative]::SelfTest())
        exit 0
    }
    $request = [Console]::In.ReadToEnd()
    if ($request.Length -gt 8192) { throw 'Request too large' }
    [Console]::Out.Write([MeoMeoChatNative]::Execute($request))
    exit 0
} catch {
    # Do not output exception contents: UIA values/contact names are private.
    [Console]::Out.Write('{"status":"error"}')
    exit 1
}
