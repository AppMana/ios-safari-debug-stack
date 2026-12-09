from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).parents[1]
HELPER_PATH = REPO_ROOT / "src" / "ios-safari-ios-link-power"
UDEV_RULES_PATH = REPO_ROOT / "udev" / "38-ios-safari-usb-stability.rules"


class UsbLinkPowerTests(unittest.TestCase):
    def _run_helper(self, action: str, device: Path, state_dir: Path) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, IOS_SAFARI_LINK_POWER_STATE_DIR=str(state_dir))
        return subprocess.run(
            [str(HELPER_PATH), action, str(device)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_add_idempotent_and_remove_restores_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            port = root / "usb2-port2"
            port.mkdir()
            policy = port / "usb3_lpm_permit"
            policy.write_text("u1_u2\n")

            device = root / "2-2"
            device.mkdir()
            (device / "port").symlink_to(port)
            state_dir = root / "state"

            res = self._run_helper("add", device, state_dir)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(policy.read_text().strip(), "0")
            state_file = state_dir / "2-2.lpm"
            self.assertTrue(state_file.exists())
            self.assertEqual(state_file.read_text().splitlines(), [str(policy), "u1_u2"])

            # Repeating add (e.g. on udev bind or package configure) must not clobber saved state.
            res2 = self._run_helper("add", Path(f"{device}/"), state_dir)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual(policy.read_text().strip(), "0")
            self.assertEqual(state_file.read_text().splitlines(), [str(policy), "u1_u2"])

            # Removing the device restores the original policy and cleans up state.
            res3 = self._run_helper("remove", device, state_dir)
            self.assertEqual(res3.returncode, 0, res3.stderr)
            self.assertEqual(policy.read_text().strip(), "u1_u2")
            self.assertFalse(state_file.exists())

    def test_ignores_ports_without_usb3_lpm_permit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            port = root / "usb1-port2"
            port.mkdir()
            device = root / "1-2"
            device.mkdir()
            (device / "port").symlink_to(port)
            state_dir = root / "state"

            res = self._run_helper("add", device, state_dir)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((state_dir / "1-2.lpm").exists())

    def test_udev_rule_covers_all_ios_usb_product_ids(self) -> None:
        rules = UDEV_RULES_PATH.read_text()
        self.assertNotIn('ATTR{product}=="iPad"', rules)
        self.assertIn(
            'ACTION=="add|bind", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", '
            'ATTR{idVendor}=="05ac", ATTR{idProduct}=="12[9a][0-9a-f]", '
            'RUN+="/usr/lib/ios-safari-debug-stack/ios-link-power add /sys%p"',
            rules,
        )
        self.assertIn(
            'ACTION=="remove", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", '
            'TEST=="/run/ios-safari-debug-stack/%k.lpm", '
            'RUN+="/usr/lib/ios-safari-debug-stack/ios-link-power remove /sys%p"',
            rules,
        )


if __name__ == "__main__":
    unittest.main()
