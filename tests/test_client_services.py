"""Tests for client service detection and interactive setup script."""

import subprocess
import unittest
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
SETUP_SCRIPT = REPO_DIR / "scripts" / "setup-client-services.sh"
INSTALL_SCRIPT = REPO_DIR / "install.sh"


class TestClientServicesScript(unittest.TestCase):
    def test_shell_syntax_all_scripts(self) -> None:
        scripts = [
            "bootstrap.sh",
            "install.sh",
            "install-agent.sh",
            "install-desktop.sh",
            "install-plasmoid.sh",
            "scripts/setup-client-services.sh",
            "scripts/bump-version.sh",
        ]
        for rel in scripts:
            path = REPO_DIR / rel
            proc = subprocess.run(
                ["bash", "-n", str(path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"bash -n failed for {rel}: {proc.stderr}")

    def test_setup_client_services_check_only_and_skip(self) -> None:
        skip = subprocess.run(
            ["bash", str(SETUP_SCRIPT), "--skip-services"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(skip.returncode, 0, skip.stderr)

        chk = subprocess.run(
            ["bash", str(SETUP_SCRIPT), "--check-only"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self.assertIn("SSH", chk.stdout)
        self.assertIn("Samba", chk.stdout)
        self.assertIn("RDP", chk.stdout)

    def test_setup_client_services_dry_run_flags(self) -> None:
        dry = subprocess.run(
            ["bash", str(SETUP_SCRIPT), "--dry-run", "--install-all-services"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)

        hlp = subprocess.run(
            ["bash", str(SETUP_SCRIPT), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(hlp.returncode, 0, hlp.stderr)
        for flag in ("--rdp-user", "--rdp-password"):
            self.assertIn(flag, hlp.stdout)

    def test_install_sh_help_lists_service_flags(self) -> None:
        proc = subprocess.run(
            ["bash", str(INSTALL_SCRIPT), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for flag in ("--install-ssh", "--install-samba", "--install-rdp", "--skip-services"):
            self.assertIn(flag, proc.stdout)


if __name__ == "__main__":
    unittest.main()
