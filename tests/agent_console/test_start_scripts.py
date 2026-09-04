from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def read_script(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_web_start_script_accepts_lan_switch() -> None:
    script = read_script("start-clideck.ps1")

    assert "[switch]$Lan" in script
    assert "[string]$MobileToken" in script
    assert "[switch]$UnsafeNoMobileToken" in script
    assert "[-Lan]" in script
    assert "if ($Lan)" in script
    assert '$HostName = "0.0.0.0"' in script
    assert '$MobileToken = "auto"' in script
    assert "$env:CLIDECK_MOBILE_TOKEN = $ResolvedMobileToken" in script
    assert "$env:CLIDECK_SERVER_HOST = $HostName" in script
    assert "Open Mobile QR inside the CliDeck window" in script
    assert "requirements-bilinote.txt" in script


def test_desktop_start_script_accepts_lan_switch() -> None:
    script = read_script("start-clideck-desktop.ps1")

    assert "[switch]$Lan" in script
    assert "[string]$MobileToken" in script
    assert "[switch]$UnsafeNoMobileToken" in script
    assert "[-Lan]" in script
    assert "if ($Lan)" in script
    assert '$HostName = "0.0.0.0"' in script
    assert '$MobileToken = "auto"' in script
    assert "$env:CLIDECK_MOBILE_TOKEN = $ResolvedMobileToken" in script
    assert "$env:CLIDECK_SERVER_HOST = $HostName" in script
    assert "Open Mobile QR inside the CliDeck desktop window" in script
    assert "requirements-bilinote.txt" in script


def test_unix_start_script_installs_bilinote_requirements() -> None:
    script = read_script("run.sh")

    assert "requirements-bilinote.txt" in script
