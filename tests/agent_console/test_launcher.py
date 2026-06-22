import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "start-clideck.ps1"
DESKTOP_LAUNCHER = ROOT / "start-clideck-desktop.ps1"
CMD_LAUNCHER = ROOT / "CliDeck.cmd"


class LauncherTests(unittest.TestCase):
    def test_primary_cmd_launcher_opens_desktop_app(self):
        text = CMD_LAUNCHER.read_text(encoding="utf-8")

        self.assertIn('start-clideck-desktop.ps1', text)
        self.assertNotIn('start-clideck.ps1" %*', text)

    def test_desktop_launcher_exposes_lan_and_mobile_token_parameters(self):
        text = DESKTOP_LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("[switch]$Lan", text)
        self.assertIn("[string]$MobileToken", text)
        self.assertIn("[switch]$UnsafeNoMobileToken", text)
        self.assertIn(".\\CliDeck.cmd [-Lan]", text)
        self.assertIn("-MobileToken auto", text)

    def test_desktop_launcher_generates_token_and_sets_mobile_environment(self):
        text = DESKTOP_LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("function New-MobileToken", text)
        self.assertIn("$bytes = New-Object 'byte[]' 24", text)
        self.assertIn("[System.Security.Cryptography.RandomNumberGenerator]::Create()", text)
        self.assertIn("$rng.GetBytes($bytes)", text)
        self.assertNotIn("RandomNumberGenerator]::Fill", text)
        self.assertIn("$MobileToken -eq \"auto\"", text)
        self.assertIn("$env:CLIDECK_MOBILE_TOKEN = $ResolvedMobileToken", text)
        self.assertIn("$env:CLIDECK_SERVER_HOST = $HostName", text)
        self.assertIn("$env:CLIDECK_SERVER_PORT = [string]$Port", text)
        self.assertIn("$env:CLIDECK_UNSAFE_NO_MOBILE_TOKEN = $UnsafeValue", text)

    def test_desktop_launcher_starts_desktop_module_not_browser_script(self):
        text = DESKTOP_LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("& $VenvPython -m agent_console.desktop --host $HostName --port $Port", text)
        self.assertNotIn("Start-Process $TargetUrl", text)
        self.assertNotIn("-m uvicorn app:app", text)

    def test_launcher_exposes_lan_and_mobile_token_parameters(self):
        text = LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("[switch]$Lan", text)
        self.assertIn("[string]$MobileToken", text)
        self.assertIn("[switch]$UnsafeNoMobileToken", text)
        self.assertIn(".\\CliDeck.cmd [-Lan]", text)
        self.assertIn("-MobileToken auto", text)

    def test_launcher_generates_token_for_auto_and_rejects_lan_without_token(self):
        text = LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("function New-MobileToken", text)
        self.assertIn("$bytes = New-Object 'byte[]' 24", text)
        self.assertIn("[System.Security.Cryptography.RandomNumberGenerator]::Create()", text)
        self.assertIn("$rng.GetBytes($bytes)", text)
        self.assertNotIn("RandomNumberGenerator]::Fill", text)
        self.assertIn("$MobileToken -eq \"auto\"", text)
        self.assertIn("LAN mode requires -MobileToken auto, -MobileToken <value>, or -UnsafeNoMobileToken.", text)

    def test_launcher_passes_mobile_environment_to_uvicorn(self):
        text = LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("$env:CLIDECK_MOBILE_TOKEN = $ResolvedMobileToken", text)
        self.assertIn("$env:CLIDECK_SERVER_HOST = $HostName", text)
        self.assertIn("$env:CLIDECK_SERVER_PORT = [string]$Port", text)
        self.assertIn("$env:CLIDECK_UNSAFE_NO_MOBILE_TOKEN = $UnsafeValue", text)
        self.assertIn("$env:CLIDECK_SERVER_NAME = $env:COMPUTERNAME", text)

    def test_launcher_uses_local_browser_url_when_binding_wildcard(self):
        text = LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("$BindHost = $HostName", text)
        self.assertIn("$BrowserHost = if ($HostName -eq \"0.0.0.0\") { \"127.0.0.1\" } else { $HostName }", text)
        self.assertIn("$Url = \"http://${BrowserHost}:${Port}/agent-console/\"", text)
        self.assertIn("& $VenvPython -m uvicorn app:app --host $BindHost --port $Port", text)

    def test_launcher_does_not_reuse_existing_local_server_for_lan_mode(self):
        text = LAUNCHER.read_text(encoding="utf-8")

        self.assertIn("$MobileLanMode = ($HostName -eq \"0.0.0.0\" -or $Lan)", text)
        self.assertIn("if (-not $MobileLanMode -and (Test-CliDeckReady $Url))", text)
        self.assertIn("if ($MobileLanMode) {", text)


if __name__ == "__main__":
    unittest.main()
