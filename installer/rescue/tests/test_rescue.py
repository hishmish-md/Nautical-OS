"""No block devices, root access, mounts or live-image operations. Use native Linux /tmp."""
from contextlib import redirect_stdout, redirect_stderr, contextmanager
import hashlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import shutil
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

TOOL = Path(__file__).resolve().parents[1] / "nautical-rescue"
loader = importlib.machinery.SourceFileLoader("rescue", str(TOOL))
rescue = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(rescue)

FSID = "e760ee37-cb3d-401f-b55b-20ac1a6c5916"
BOOT = "17874ed6-117d-4c9f-8db0-3ca11eec8282"
LUKS = "f35384da-7d32-456b-b0d5-f7360ebdff4d"
EFI = "AB12-CD34"
POOL, ROOT = "/mnt/pool", "/mnt/nautical"
IDENT = uuid.UUID(FSID).bytes


def put(path, text):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    path.chmod(0o644)


def metadata(encrypted):
    device = "/dev/mapper/luks-" + LUKS if encrypted else "/dev/vda3"
    root = device if encrypted else "UUID=" + FSID
    crypttab = f"luks-{LUKS} UUID={LUKS} none \n" if encrypted else "# No mappings\n"
    fstab = (f"UUID={EFI} /boot/efi vfat defaults,umask=0077 0 2\n"
             f"UUID={BOOT} /boot ext4 defaults 0 2\n")
    fstab += "".join(f"{root} {p} btrfs subvol=/{s},defaults,noatime,compress=zstd:1 0 0\n"
                     for p, s in rescue.SUBVOLUMES.items())
    mounts = []
    for ident, fsroot, location, flags, fs, source in (
            ("10", "/", POOL, "rw", "btrfs", device),
            ("11", "/@", ROOT, "ro", "btrfs", device),
            ("12", "/", ROOT + "/boot", "ro", "ext4", "/dev/vda2"),
            ("13", "/", ROOT + "/boot/efi", "ro", "vfat", "/dev/vda1")):
        mounts.append(rescue.Mount(ident, fsroot, location, frozenset([flags]), fs, source))
    return mounts, fstab, crypttab, root


class Rehearsal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="nautical-rescue-fixture-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.pool, self.boot, self.efi = [self.base / p for p in ("pool", "boot", "efi")]
        self.root = self.pool / "@"
        self.store = self.root / ".snapshots"
        self.snapshot = self.store / "1/snapshot"
        self.clone = self.pool / "@nautical-rescue-1"
        self.pending = self.pool / ".nautical-rescue-1.incomplete"
        self.args = SimpleNamespace(pool=POOL, root=ROOT, snapshot="1", action="clone")
        self.stdout = io.StringIO()
        self.enterContext(redirect_stdout(self.stdout))
        self.enterContext(redirect_stderr(self.stdout))
        self.volumes = {}
        real_fstat = os.fstat

        def owned(fd):
            # Fixtures belong to the current unprivileged CI operator.
            data = list(real_fstat(fd))
            data[stat.ST_UID] = 0
            return os.stat_result(data)

        self.enterContext(patch.object(os, "fstat", side_effect=owned))
        self.capacity = SimpleNamespace(f_frsize=4096, f_bavail=4 * 1024**2)
        self.enterContext(patch.object(os, "fstatvfs", return_value=self.capacity))
        self.enterContext(patch.object(rescue, "live"))
        self.enterContext(patch.object(rescue, "mounts", side_effect=lambda: self.rows))
        self.enterContext(patch.object(rescue, "mounted", side_effect=self.mounted))
        self.enterContext(patch.object(rescue, "filesystem", return_value=FSID))
        self.enterContext(patch.object(rescue, "volume", side_effect=self.volume))
        self.devices = self.enterContext(patch.object(rescue, "source_devices", return_value=("vda", 2)))
        self.confirm = self.enterContext(patch.object(rescue, "confirm"))
        self.create = self.enterContext(patch.object(rescue, "create_snapshot", side_effect=self.fixture_copy))

    def mounted(self, stack, row):
        path = {POOL: self.pool, ROOT: self.root, ROOT + "/boot": self.boot, ROOT + "/boot/efi": self.efi}
        fd = os.open(path[row.location], rescue.DIR)
        stack.callback(os.close, fd)
        return fd

    def register(self, path, tree_id, parent, flags=0, origin=rescue.EMPTY):
        info = rescue.Volume(tree_id, parent, flags, uuid.UUID(int=tree_id).bytes, origin)
        self.volumes[path.stat().st_ino] = info
        return info

    def volume(self, fd):
        return self.volumes[os.fstat(fd).st_ino]

    def fixture_copy(self, fd, source, name):
        self.assertEqual(os.fstat(fd).st_ino, self.pool.stat().st_ino)
        self.assertEqual(os.fstat(source).st_ino, self.snapshot.stat().st_ino)
        self.assertEqual(name, self.pending.name)
        shutil.copytree(self.snapshot, self.pending, symlinks=True)
        self.register(self.pending, 301, 5, origin=self.volume(source).uuid)

    def prepare(self, encrypted=False):
        self.rows, fstab, crypttab, root = metadata(encrypted)
        for name in rescue.SUBVOLUMES.values():
            (self.pool / name).mkdir(parents=True)
        self.register(self.pool, 5, 0)
        for i, name in enumerate(rescue.SUBVOLUMES.values(), 256):
            self.register(self.pool / name, i, 5)
        for folder in ("boot", "home", "var/cache", "var/log", "var/lib/nautical/models",
                       "var/lib/pacman/local", "etc/systemd/system", "opt"):
            (self.root / folder).mkdir(parents=True)
        put(self.root / "usr/share/nautical/os-release", "ID=nautical\nID_LIKE=arch\n")
        (self.root / "etc/os-release").symlink_to("../usr/share/nautical/os-release")
        put(self.root / "etc/fstab", fstab)
        put(self.root / "etc/crypttab", crypttab)
        put(self.root / "etc/snapper/configs/root", 'SUBVOLUME="/"\nFSTYPE="btrfs"\n')
        put(self.root / "etc/mkinitcpio.conf.d/90-nautical.conf",
            "HOOKS=(base systemd block " + ("sd-encrypt" if encrypted else "") + " filesystems)\n")
        for file in ("passwd", "shadow", "group", "gshadow", "sudoers", "default/grub", "machine-id"):
            put(self.root / "etc" / file, "test-marker-" + file)
        put(self.root / "opt/payload", "snapshot state")
        put(self.pool / "@home/user/important", "private fixture")
        put(self.pool / "@models/a-model", "original model")
        image = bytearray(1024)
        image[0:2] = b"MZ"
        struct.pack_into("<I", image, 60, 128)
        image[128:134], image[152:154], image[220:222] = b"PE\0\0\x64\x86", b"\x0b\x02", b"\x0a\x00"
        for name in ("Nautical/grubx64.efi", "BOOT/BOOTX64.EFI"):
            put(self.efi / "EFI" / name, bytes(image))
        unlock = f"rd.luks.name={LUKS}=luks-{LUKS}" if encrypted else ""
        grub = ""
        for kernel in ("linux", "linux-lts"):
            image = b"MZ" + bytes(512) + b"HdrS" + bytes(rescue.MIB) + kernel.encode()
            put(self.boot / ("vmlinuz-" + kernel), image)
            put(self.boot / f"initramfs-{kernel}.img", b"070701" + bytes(rescue.MIB) + kernel.encode())
            modules = self.root / "usr/lib/modules" / ("7.1-real-" + kernel)
            put(modules / "vmlinuz", image)
            put(modules / "pkgbase", kernel + "\n")
            put(modules / "modules.dep", "extramodules/nvidia.ko.zst:\n")
            put(modules / "modules.builtin", "kernel/fs/btrfs/btrfs.ko\n")
            put(modules / "extramodules/nvidia.ko.zst", "test module")
            grub += f"linux /vmlinuz-{kernel} root={root} rootflags=subvol=@ {unlock}\n"
            grub += f"initrd /initramfs-{kernel}.img\n"
        grub += ("menuentry 'Nautical Linux LTS - Text recovery' --id nautical-text-recovery {\n"
                 f"search --set=root {BOOT}\n"
                 f"linux /vmlinuz-linux-lts root={root} rootflags=subvol=/@ {unlock} "
                 "systemd.unit=multi-user.target nomodeset\ninitrd /initramfs-linux-lts.img\n}\n")
        put(self.boot / "grub/grub.cfg", grub)
        shutil.copytree(self.root, self.base / "copy", symlinks=True)
        put(self.store / "1/info.xml", "<snapshot><num>1</num><type>single</type></snapshot>")
        (self.base / "copy").rename(self.snapshot)
        (self.snapshot / ".snapshots").mkdir()
        self.register(self.store, 298, 256)
        self.register(self.snapshot, 299, 298, 1, uuid.UUID(int=256).bytes)
        put(self.root / "opt/payload", "current state")


    def originals(self):
        result = {}
        for directory in (self.root, self.boot, self.efi, self.pool / "@home", self.pool / "@models"):
            for item in directory.rglob("*"):
                result[str(item.relative_to(self.base))] = (
                    os.readlink(item) if item.is_symlink() else
                    hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else "directory")
        return result

    def reject(self):
        with self.assertRaises((OSError, rescue.Refusal)):
            rescue.run(self.args)
        self.assertFalse(self.clone.exists())
        self.create.assert_not_called()

    def test_preview_then_commit_retains_original_and_isolates_clone(self):
        self.prepare()
        before = self.originals()
        self.args.action = "plan"
        rescue.run(self.args)
        self.confirm.assert_not_called()
        self.create.assert_not_called()
        self.args.action = "clone"
        rescue.run(self.args)
        self.confirm.assert_called_once()
        self.create.assert_called_once()
        self.assertEqual(self.originals(), before)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.clone / "opt/payload").read_text(), "snapshot state")
        self.assertFalse(list((self.clone / ".snapshots").iterdir()))
        for name in rescue.MASKS:
            self.assertEqual(os.readlink(self.clone / "etc/systemd/system" / name), "/dev/null")
        rows = {r[1]: r for r in rescue.table((self.clone / "etc/fstab").read_text())}
        self.assertIn("subvol=/@nautical-rescue-1", rows["/"][3].split(","))
        self.assertIn("ro", rows["/home"][3].split(","))
        for item in ("/boot", "/boot/efi", "/var/lib/nautical/models"):
            self.assertTrue({"noauto", "ro"} <= set(rows[item][3].split(",")))
        for item in ("/var/log", "/var/cache"):
            self.assertEqual(rows[item][2], "tmpfs")
        self.assertNotIn("test-marker", self.stdout.getvalue())
        self.assertNotIn(FSID, self.stdout.getvalue())
        with self.assertRaises(rescue.Refusal):
            rescue.run(self.args)
        self.create.assert_called_once()

    def test_luks_mapping_retained(self):
        self.prepare(encrypted=True)
        rescue.run(self.args)
        self.assertEqual((self.clone / "etc/crypttab").read_bytes(), (self.root / "etc/crypttab").read_bytes())
        self.assertIn("/dev/mapper/luks-" + LUKS + " / btrfs", (self.clone / "etc/fstab").read_text())

    def test_unsafe_snapshot_ancestry_or_read_write_source(self):
        self.prepare()
        inode = self.snapshot.stat().st_ino
        source = self.volumes[inode]
        for changes in ({"flags": 0}, {"flags": 2}, {"parent": 999}, {"origin": rescue.EMPTY}):
            self.volumes[inode] = source._replace(**changes)
            self.reject()

    def test_kernel_modules_identity_and_boot_mismatch(self):
        self.prepare()
        destructive_inputs = [self.snapshot / "usr/lib/modules/7.1-real-linux/vmlinuz",
                              self.snapshot / "usr/lib/modules/7.1-real-linux-lts/extramodules/nvidia.ko.zst",
                              self.snapshot / "etc/shadow", self.snapshot / "etc/crypttab",
                              self.boot / "grub/grub.cfg", self.efi / "EFI/BOOT/BOOTX64.EFI",
                              self.boot / "initramfs-linux.img"]
        for path in destructive_inputs:
            before = path.read_bytes()
            with self.subTest(file=path.name):
                put(path, "changed")
                self.reject()
                put(path, before)
        put(self.snapshot / "boot/unexpected-data", "unexpected data in /boot")
        self.reject()

    def test_reject_swap_or_unrecognized_layout(self):
        self.prepare()
        fstab = self.root / "etc/fstab"
        before = fstab.read_text()
        for altered in (before + "/swapfile none swap defaults 0 0\n", before.replace("@home", "@private"),
                        before.replace("umask=0077", "defaults"), before.replace(FSID, BOOT)):
            put(fstab, altered)
            put(self.snapshot / "etc/fstab", altered)
            self.reject()

    def test_unpaired_initramfs_and_duplicated_root_flags(self):
        self.prepare()
        grub = self.boot / "grub/grub.cfg"
        before = grub.read_text()
        for altered in (before.replace("initramfs-linux.img", "initramfs-linux-lts.img"),
                        before.replace("rootflags=subvol=/@", "rootflags=subvol=/@ rootflags=subvol=/@home")):
            put(grub, altered)
            self.reject()

    def test_recheck_disk_identity_before_writes(self):
        self.prepare()
        self.confirm.side_effect = lambda _: setattr(self.devices, "return_value", ("vda", 3))
        self.reject()
        self.confirm.assert_called_once()

    def test_mount_guard_and_snapshot_name(self):
        self.prepare()
        original = self.rows
        for rows in (original + [original[0]], original[:3],
                     original + [original[2]._replace(location=ROOT + "/etc")],
                     original + [original[1]._replace(location="/elsewhere")],
                     [original[0]._replace(options=frozenset(["ro"])), *original[1:]],
                     [*original[:3], original[3]._replace(options=frozenset(["rw"]))]):
            self.rows = rows
            self.reject()
        self.rows = original
        for number in ("0", "01", "../../1", "-1", "+1", "", "1234567890"):
            self.args.snapshot = number
            self.reject()

    def test_no_symlink_or_incomplete_publication(self):
        self.prepare()
        fstab = self.snapshot / "etc/fstab"
        fstab.rename(self.snapshot / "etc/hidden")
        fstab.symlink_to(self.root / "etc/fstab")
        self.reject()

    def test_failed_preparation_keeps_incomplete_private_sibling(self):
        self.prepare()
        before = self.originals()
        with patch.object(os, "replace", side_effect=OSError("fixture interruption")), self.assertRaises(OSError):
            rescue.run(self.args)
        self.assertTrue(self.pending.is_dir())
        self.assertFalse(self.clone.exists())
        self.assertEqual(self.originals(), before)
        with self.assertRaises(rescue.Refusal):
            rescue.run(self.args)
        self.create.assert_called_once()

    def test_cancel_no_writes(self):
        self.prepare()
        self.confirm.side_effect = rescue.Refusal("Cancelled before creation.")
        self.reject()

    def test_low_space_before_confirmation(self):
        self.prepare()
        self.capacity.f_bavail = 2 * 1024**2 - 1
        self.reject()
        self.confirm.assert_not_called()

    @unittest.skipUnless(os.environ.get("NAUTICAL_VM_FIXTURES"), "Optional real VM metadata")
    def test_actual_vm_metadata(self):
        self.prepare()
        supplied = Path(os.environ["NAUTICAL_VM_FIXTURES"])
        fstab = (supplied / "fstab").read_text()
        rootid = next(row[0][5:] for row in rescue.table(fstab) if row[1] == "/")
        settings = rescue.layout(fstab, (supplied / "crypttab").read_text(), rootid)
        put(self.root / "etc/snapper/configs/root", (supplied / "root").read_bytes())
        put(self.boot / "grub/grub.cfg", (supplied / "grub.cfg").read_bytes())
        with self.root_fd() as (root, boot, efi):
            rescue.snapshot_metadata(root, "1")
            rescue.boot_images(boot, efi, settings)

    @contextmanager
    def root_fd(self):
        with rescue.ExitStack() as stack:
            yield tuple(self.mounted(stack, row) for row in self.rows[1:])


class Interfaces(unittest.TestCase):
    def test_clone_does_not_watch_or_edit_the_installed_snapshot_menu(self):
        self.assertIn("grub-btrfsd.service", rescue.MASKS)
        self.assertIn("snapper-cleanup.timer", rescue.MASKS)
        for encrypted in (False, True):
            _, fstab, crypttab, _ = metadata(encrypted)
            proof = SimpleNamespace(settings=rescue.layout(fstab, crypttab, FSID),
                                    destination="@nautical-rescue-1")
            rows = {row[1]: row[3].split(",") for row in rescue.table(rescue.rescue_fstab(proof))}
            for point in ("/boot", "/boot/efi", "/var/lib/nautical/models"):
                self.assertTrue({"ro", "noauto"} <= set(rows[point]))
            self.assertIn("ro", rows["/home"])
            self.assertNotIn("/.snapshots", rows)

    def test_devices_share_physical_disk_and_luks_container(self):
        with tempfile.TemporaryDirectory(prefix="nautical-rescue-sysfs-") as folder:
            root = Path(folder)
            disks = {}
            for index in (1, 2, 3):
                disks[index] = root / "vda" / f"vda{index}"
                put(disks[index] / "partition", str(index))
            put(root / "vda/diskseq", "52")
            disks[4] = root / "dm-0"
            put(disks[4] / "dm/uuid", "CRYPT-LUKS2-" + LUKS.replace("-", "") + "-luks-" + LUKS)
            (disks[4] / "slaves").mkdir()
            (disks[4] / "slaves/vda3").symlink_to(disks[3])
            names = {"/dev/vda1": 1, "/dev/vda2": 2, "/dev/vda3": 3, "/dev/mapper/luks-" + LUKS: 4,
                     "/dev/disk/by-uuid/" + EFI: 1, "/dev/disk/by-uuid/" + BOOT: 2,
                     "/dev/disk/by-uuid/" + LUKS: 3}
            with patch.object(rescue, "block", side_effect=names.__getitem__), \
                    patch.object(rescue, "sysfs", side_effect=disks.__getitem__):
                for encrypted in (False, True):
                    rows, fstab, crypttab, _ = metadata(encrypted)
                    selected = rescue.selected_mounts(rows, POOL, ROOT, True)
                    settings = rescue.layout(fstab, crypttab, FSID)
                    names["/dev/disk/by-uuid/" + FSID] = 4 if encrypted else 3
                    self.assertEqual(rescue.source_devices(selected, ROOT, settings, FSID), ("vda", 52))
                other = root / "vdb/vdb1"
                put(other / "partition", "1")
                disks[1] = other
                with self.assertRaises(rescue.Refusal):
                    rescue.source_devices(selected, ROOT, settings, FSID)

    def test_ioctl_abi_without_kernel_operations(self):
        def simulate(fd, command, buffer):
            if command == rescue.FS_INFO:
                self.assertEqual(len(buffer), 1024)
                struct.pack_into("<Q16s", buffer, 8, 1, IDENT)
            elif command == rescue.GET_SUBVOL_INFO:
                self.assertEqual(len(buffer), 504)
                struct.pack_into("<Q", buffer, 0, 299)
                struct.pack_into("<Q", buffer, 264, 298)
                struct.pack_into("<Q", buffer, 288, 1)
                buffer[296:312] = IDENT
            else:
                self.assertEqual(command, rescue.SNAP_CREATE_V2)
                self.assertEqual(len(buffer), 4096)
                self.assertEqual(struct.unpack_from("<q", buffer)[0], 7)
                self.assertEqual(buffer[8:56], bytes(48))
                self.assertEqual(buffer[56:].rstrip(b"\0"), b".nautical-rescue-1.incomplete")

        with patch.object(rescue.fcntl, "ioctl", side_effect=simulate), \
                patch.object(os, "fstat", return_value=SimpleNamespace(st_ino=256)):
            self.assertEqual(rescue.filesystem(6), FSID)
            self.assertEqual(rescue.volume(7), rescue.Volume(299, 298, 1, IDENT, rescue.EMPTY))
            rescue.create_snapshot(6, 7, ".nautical-rescue-1.incomplete")
            with self.assertRaises(rescue.Refusal):
                rescue.create_snapshot(6, 7, "../invalid")

    def test_exact_confirmation_and_console(self):
        proof = SimpleNamespace(token="CLONE 1 ABC")
        with patch.object(rescue.sys.stdin, "isatty", return_value=True), \
                patch.object(rescue.sys.stdout, "isatty", return_value=True), \
                patch.object(os, "ttyname", return_value="/dev/tty1") as tty, \
                patch("builtins.input", return_value=proof.token) as answer:
            rescue.confirm(proof)
            answer.return_value += " "
            with self.assertRaises(rescue.Refusal):
                rescue.confirm(proof)
            tty.return_value = "/dev/pts/0"
            with self.assertRaises(rescue.Refusal):
                rescue.confirm(proof)


if __name__ == "__main__":
    unittest.main(verbosity=2)
