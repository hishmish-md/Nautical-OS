# Install Nautical alongside Windows on one NVMe drive

**Preview 17 installer 26 passed VM qualification.** Real Windows, BitLocker and the Lenovo LOQ are unverified. Read the [qualification report](qualification-windows-26.md). Build 24 can erase the selected disk. Build 25 stopped during bootloader setup. Avoid both for this laptop.

## Identify the image

The file must be `nautical-0.1.0-26-alongside-x86_64.iso`. Use a separate empty USB stick of at least 8 GB. Imaging will erase that USB. Verify the filename, digest and signature first. Keep the Windows backup on different media.

From PowerShell in the image folder, run the following read-only check.

```powershell
$iso = 'nautical-0.1.0-26-alongside-x86_64.iso'
$expected = '882822dd17276cf42d4afe18eb92b31793ed2d5c5683c7ebe9bbc8589b7c43a6'
if ((Get-FileHash -LiteralPath $iso -Algorithm SHA256).Hash -ne $expected) { throw 'Stop. Image mismatch.' }
```

With GnuPG installed, compare the signing fingerprint in the [report](qualification-windows-26.md) through a trusted channel before relying on the bundled public key. Stop on a mismatch.

```powershell
gpg --show-keys --fingerprint .\nautical-builder.asc
gpgv --keyring (Resolve-Path .\nautical.gpg).Path "$iso.sig" "$iso"
```

Use the **alongside-only** ISO. Its welcome button must say **Install alongside Windows**. If you see **Erase disk**, cancel and check your image. Earlier desktop installers can erase the selected drive.

**139 GB free inside C: still belongs to Windows.** The installer requires a single unallocated area immediately after the Windows partition. Windows must create that space first. Any partition or firmware change carries risk. This guide does not certify a particular laptop or partition layout.

## 1. Check Windows first

1. Plug in AC power. Make a verified backup on separate storage, prepare Windows recovery media and disconnect the backup drive. Finish pending Windows updates.
2. From the release folder containing the check script on the laptop, open PowerShell as Administrator and run the [read-only Windows check](../tools/windows/Check-Nautical.ps1).

   ```powershell
   .\Check-Nautical.ps1
   ```

3. Confirm that the intended internal disk and volume are healthy, with GPT, NTFS and 64-bit UEFI. Compare the disk number and size with Disk Management. Inspect `MaxWindowsShrinkMiB`, `GapAfterSystemMiB` and `LargestUnallocatedMiB` separately. The last value may refer to a gap elsewhere. Use Disk Management to confirm where the gap is. To compare the internal drive identity locally, run `Get-Disk -Number (Get-Partition -DriveLetter C).DiskNumber | Select-Object FriendlyName, SerialNumber, Size`. Keep the serial number private. Resolve unknown results in Windows before proceeding.
4. Check **Device encryption** or **Manage BitLocker**. If encrypted, verify that you can retrieve the matching [BitLocker recovery key](https://support.microsoft.com/en-us/windows/security/encryption/find-your-bitlocker-recovery-key) from another device. Keep it private and available offline. Stop if the key is unavailable or encryption is changing.
5. This image requires Secure Boot off. Disabling Secure Boot reduces boot protection and can trigger BitLocker recovery. If Secure Boot is enabled, proceed only with a recovery plan and authorization to change the laptop. Follow [Microsoft's BitLocker precautions](https://learn.microsoft.com/en-us/troubleshoot/windows-client/windows-security/suspend-bitlocker-protection-non-microsoft-updates) for any necessary suspension and prompt resumption of protection. Keep UEFI enabled. Leave the TPM, firmware keys and storage controller settings alone.

## 2. Make room in Disk Management

Skip shrinking if the correct gap already exists. Otherwise open `diskmgmt.msc`, right-click **C:** and choose **Shrink Volume**. Follow [Microsoft's shrink guide](https://learn.microsoft.com/en-us/windows-server/storage/disk-management/shrink-a-basic-volume).

- For the recommended 80 GiB, enter **81920 MB** only if Windows offers that much and enough room will remain for your Windows files and updates.
- If less is available, the smallest supported installation needs **35840 MB** (35 GiB) of contiguous usable space. Windows may limit the shrink because some files cannot move. If space is insufficient, stop.
- Leave the resulting black bar marked **Unallocated**. Do not create a volume, format it, delete a recovery partition or move the EFI and Microsoft reserved partitions.

The installer also checks for an active Windows Boot Manager entry and space on the existing FAT32 EFI partition. If it reports insufficient EFI space, stop. Never delete boot files to free space.

If a BitLocker or Secure Boot check is unknown, stop and resolve it first. Check that Windows still starts normally. Save your work and use **Restart** to boot the USB. Avoid hibernation and hybrid shutdown.

## 3. Review the installer

1. On the Lenovo LOQ 15IAX9, press **F12** repeatedly at startup and choose the UEFI USB from the [one-time boot menu](https://download.lenovo.com/pccbbs/pubs/loq_15_16/html_en/EN/select_boot_devices.html).
2. Select **Install alongside Windows**. Compare the drive model, serial or disk ID, and available space to your Windows records. If setup rejects the layout or the drive is missing, stop. Do not remove existing partitions to force detection.
3. Enter the total size in whole GiB and select **Review alongside setup**. The final review must match the intended unallocated area. For 80 GiB it should show **2 GiB ext4** for boot and **78 GiB Btrfs** for Linux. Both are **unencrypted**, even with BitLocker on Windows.
4. Proceed only if the plan matches. Setup updates the GPT to add two partitions. It uses the existing EFI system partition without formatting it, adds `EFI/Nautical/grubx64.efi` and appends a Nautical firmware entry after the existing boot order. Windows Boot Manager keeps its place. The installed system mounts the shared EFI partition read-only.

![Final review on a simulated 500 GB drive. Verify your own identifiers.](images/preview17/alongside-review.png)

## 4. Confirm both boot paths

Remove the USB when setup finishes. Windows may start automatically. Use **F12 → Nautical** to open GRUB, confirm **Windows Boot Manager** is visible and boot Nautical. Restart and try Windows from GRUB. Also verify **F12 → Windows Boot Manager** directly, check your files and confirm that BitLocker protection has resumed if previously enabled.

If the installer fails after confirmation, the disk may already have changed. Save the error and stop before retrying. If GRUB fails, try **Windows Boot Manager** directly from the firmware menu. Use the matching recovery key if BitLocker prompts for it. If Windows is missing, start Windows recovery media to inspect the system. Avoid any reset, format or automatic reinstall while diagnosing the failure.

## Hardware checks still open

- Record whether the Lenovo sees the NVMe and the expected free space without changing the storage mode.
- Boot Windows directly, then through GRUB. Confirm sign-in, personal files, Windows Recovery and BitLocker status.
- Boot Nautical and Linux LTS. Check keyboard, touchpad, Wi-Fi, display switching, battery, suspend and resume.
- Recheck both boot paths after normal updates. Have recovery media available before testing changes.
