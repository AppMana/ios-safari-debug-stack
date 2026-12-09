from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).parents[1]
HELPER_PATH = REPO_ROOT / "src" / "ios-safari-thunderbolt-usb-stability"
UDEV_RULES_PATH = REPO_ROOT / "udev" / "38-ios-safari-usb-stability.rules"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class ThunderboltUsbStabilityTests(unittest.TestCase):
    def _run_helper(self, sysfs_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, IOS_SAFARI_SYSFS_ROOT=str(sysfs_root))
        return subprocess.run(
            [str(HELPER_PATH), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _build_discrete_thunderbolt_sysfs(self, root: Path) -> dict[str, Path]:
        # Discrete Thunderbolt PCIe switch: 04:00.0 -> {05:00.0 -> 06:00.0/domain0, 05:02.0 -> 3a:00.0 -> usb2}
        tb_root = root / "devices" / "pci0000:00" / "0000:02:02.0" / "0000:04:00.0"
        ds_nhi = tb_root / "0000:05:00.0"
        nhi = ds_nhi / "0000:06:00.0"
        dom = nhi / "domain0"

        for bridge in (tb_root, ds_nhi):
            _write(bridge / "class", "0x060400\n")
            _write(bridge / "vendor", "0x8086\n")
            _write(bridge / "device", "0x15ea\n")
            _write(bridge / "power" / "control", "auto\n")

        _write(nhi / "class", "0x088000\n")
        _write(nhi / "vendor", "0x8086\n")
        _write(nhi / "device", "0x15eb\n")
        _write(nhi / "power" / "control", "auto\n")
        dom.mkdir(parents=True, exist_ok=True)

        tb_bus_dom = root / "bus" / "thunderbolt" / "devices" / "domain0"
        tb_bus_dom.parent.mkdir(parents=True, exist_ok=True)
        tb_bus_dom.symlink_to(dom)

        ds_xhci = tb_root / "0000:05:02.0"
        _write(ds_xhci / "class", "0x060400\n")
        _write(ds_xhci / "vendor", "0x8086\n")
        _write(ds_xhci / "device", "0x15ea\n")
        _write(ds_xhci / "power" / "control", "auto\n")

        xhci = ds_xhci / "0000:3a:00.0"
        _write(xhci / "class", "0x0c0330\n")
        _write(xhci / "vendor", "0x8086\n")
        _write(xhci / "device", "0x15ec\n")
        _write(xhci / "power" / "control", "auto\n")

        usb2 = xhci / "usb2"
        _write(usb2 / "idVendor", "1d6b\n")
        _write(usb2 / "power" / "control", "auto\n")
        port1 = usb2 / "2-0:1.0" / "usb2-port1"
        port2 = usb2 / "2-0:1.0" / "usb2-port2"
        _write(port1 / "usb3_lpm_permit", "u1_u2\n")
        _write(port2 / "usb3_lpm_permit", "u1_u2\n")

        # Arbitrary non-Apple USB device under Thunderbolt.
        tb_usb_dev = usb2 / "2-2"
        _write(tb_usb_dev / "idVendor", "1234\n")
        _write(tb_usb_dev / "idProduct", "5678\n")
        _write(tb_usb_dev / "power" / "control", "auto\n")
        (tb_usb_dev / "port").symlink_to(port2)

        # Unrelated motherboard USB controller outside Thunderbolt.
        other_xhci = root / "devices" / "pci0000:00" / "0000:02:08.0" / "0000:78:00.1"
        _write(other_xhci / "vendor", "0x1022\n")
        _write(other_xhci / "device", "0x149c\n")
        _write(other_xhci / "power" / "control", "auto\n")
        other_port = other_xhci / "usb4" / "4-0:1.0" / "usb4-port1"
        _write(other_port / "usb3_lpm_permit", "u1_u2\n")
        other_usb_dev = other_xhci / "usb4" / "4-1"
        _write(other_usb_dev / "idVendor", "1234\n")
        _write(other_usb_dev / "power" / "control", "auto\n")
        (other_usb_dev / "port").symlink_to(other_port)

        return {
            "tb_root": tb_root,
            "xhci": xhci,
            "port1": port1,
            "port2": port2,
            "tb_usb_dev": tb_usb_dev,
            "other_xhci": other_xhci,
            "other_port": other_port,
            "other_usb_dev": other_usb_dev,
        }

    def test_apply_covers_all_ports_under_thunderbolt_and_ignores_other_controllers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp)
            nodes = self._build_discrete_thunderbolt_sysfs(sysfs)

            res = self._run_helper(sysfs, "apply")
            self.assertEqual(res.returncode, 0, res.stderr)

            self.assertEqual((nodes["tb_root"] / "power" / "control").read_text().strip(), "on")
            self.assertEqual((nodes["xhci"] / "power" / "control").read_text().strip(), "on")
            self.assertEqual((nodes["port1"] / "usb3_lpm_permit").read_text().strip(), "0")
            self.assertEqual((nodes["port2"] / "usb3_lpm_permit").read_text().strip(), "0")
            self.assertEqual((nodes["tb_usb_dev"] / "power" / "control").read_text().strip(), "on")

            # Non-Thunderbolt controller and ports remain untouched.
            self.assertEqual((nodes["other_xhci"] / "power" / "control").read_text().strip(), "auto")
            self.assertEqual((nodes["other_port"] / "usb3_lpm_permit").read_text().strip(), "u1_u2")
            self.assertEqual((nodes["other_usb_dev"] / "power" / "control").read_text().strip(), "auto")

    def test_usb_event_applies_to_any_device_below_thunderbolt_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp)
            nodes = self._build_discrete_thunderbolt_sysfs(sysfs)

            res_other = self._run_helper(sysfs, "usb", str(nodes["other_usb_dev"]))
            self.assertEqual(res_other.returncode, 0, res_other.stderr)
            self.assertEqual((nodes["other_port"] / "usb3_lpm_permit").read_text().strip(), "u1_u2")

            res_tb = self._run_helper(sysfs, "usb", str(nodes["tb_usb_dev"]))
            self.assertEqual(res_tb.returncode, 0, res_tb.stderr)
            self.assertEqual((nodes["port2"] / "usb3_lpm_permit").read_text().strip(), "0")
            self.assertEqual((nodes["tb_usb_dev"] / "power" / "control").read_text().strip(), "on")

    def test_usb_event_covers_integrated_usb4_port_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = Path(tmp)
            port = sysfs / "devices" / "pci0000:00" / "0000:00:0d.0" / "usb2" / "2-0:1.0" / "usb2-port1"
            _write(port / "usb3_lpm_permit", "u1_u2\n")
            usb4_target = sysfs / "devices" / "pci0000:00" / "0000:00:0d.2" / "domain0" / "0-0" / "usb4_port1"
            usb4_target.mkdir(parents=True, exist_ok=True)
            (port / "usb4_port").symlink_to(usb4_target)

            dev = sysfs / "devices" / "pci0000:00" / "0000:00:0d.0" / "usb2" / "2-1"
            _write(dev / "power" / "control", "auto\n")
            (dev / "port").symlink_to(port)

            res = self._run_helper(sysfs, "usb", str(dev))
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((port / "usb3_lpm_permit").read_text().strip(), "0")
            self.assertEqual((dev / "power" / "control").read_text().strip(), "on")

    def test_udev_rules_do_not_special_case_thunderbolt_or_usb_devices(self) -> None:
        rules = UDEV_RULES_PATH.read_text()
        self.assertNotIn('ATTR{product}=="iPad"', rules)
        self.assertNotIn("0x15ea", rules)
        self.assertNotIn("0x15ec", rules)
        self.assertIn(
            'ACTION=="add|bind", SUBSYSTEM=="thunderbolt", '
            'RUN+="/usr/lib/ios-safari-debug-stack/thunderbolt-usb-stability apply"',
            rules,
        )
        self.assertIn(
            'ACTION=="add|bind", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", '
            'RUN+="/usr/lib/ios-safari-debug-stack/thunderbolt-usb-stability usb /sys%p"',
            rules,
        )


if __name__ == "__main__":
    unittest.main()
