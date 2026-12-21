# Read-only Windows preflight for Nautical. Run on the Windows laptop as Administrator.
# Does not enumerate recovery passwords, serial numbers, files or account identifiers.
& {
    $ErrorActionPreference = 'Stop'
    $letter = $env:SystemDrive.TrimEnd(':')
    $part = Get-Partition -DriveLetter $letter
    $disk = Get-Disk -Number $part.DiskNumber
    $vol = Get-Volume -DriveLetter $letter
    $parts = @(Get-Partition -DiskNumber $part.DiskNumber | Sort-Object Offset)
    # Only count a gap bounded by the next partition. Disk Management is the
    # authority when C is last, since the backup GPT also uses space at the end.
    $endOfSystem = [uint64]$part.Offset + [uint64]$part.Size
    $following = $parts | Where-Object { $_.Offset -ge $endOfSystem } | Select-Object -First 1
    $gapAfterSystem = 'Check Disk Management'
    if ($null -ne $following) {
        $gapAfterSystem = [math]::Floor(([decimal]$following.Offset - $endOfSystem) / 1MB)
    }
    $secureBoot = 'Unknown'
    $encryption = 'Unknown'
    $shrink = 'Unknown'
    $fast = 'Unknown'
    try {
        $secureBoot = if (Confirm-SecureBootUEFI -ErrorAction Stop) { 'On' } else { 'Off' }
    } catch { Write-Host 'Could not read Secure Boot. Check System Information (msinfo32).' }
    try {
        $state = Get-CimInstance -Namespace 'root/CIMV2/Security/MicrosoftVolumeEncryption' -ClassName Win32_EncryptableVolume -Filter "DriveLetter='$($letter):'" -Property DriveLetter,ProtectionStatus,ConversionStatus -ErrorAction Stop
        if ($null -ne $state) {
            $encryption = if ($state.ProtectionStatus -eq 1) { 'Protected' }
                          elseif ($state.ConversionStatus -eq 0 -and $state.ProtectionStatus -eq 0) { 'Fully decrypted' }
                          else { 'Encrypted, suspended, changing or unknown' }
        }
    } catch { Write-Host 'Check Device encryption or Manage BitLocker in Windows.' }
    try {
        $cap = Get-PartitionSupportedSize -DriveLetter $letter -ErrorAction Stop
        if ($cap.SizeMin -gt 0 -and $cap.SizeMin -le $part.Size) {
            $shrink = [math]::Floor(($part.Size - $cap.SizeMin) / 1MB)
        }
    } catch { Write-Host 'Use Disk Management to check the maximum shrink amount.' }
    try {
        $fast = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled).HiberbootEnabled
    } catch {}
    [pscustomobject]@{
        SystemDrive = "$($letter):"
        DiskNumber = $disk.Number
        DiskSizeGiB = [math]::Round($disk.Size / 1GB, 1)
        DiskHealth = [string]$disk.HealthStatus
        Bus = [string]$disk.BusType
        PartitionStyle = [string]$disk.PartitionStyle
        LogicalSectorBytes = $disk.LogicalSectorSize
        Filesystem = [string]$vol.FileSystem
        VolumeHealth = [string]$vol.HealthStatus
        FreeInsideWindowsGiB = [math]::Round($vol.SizeRemaining / 1GB, 1)
        LargestUnallocatedMiB = [math]::Floor($disk.LargestFreeExtent / 1MB)
        GapAfterSystemMiB = $gapAfterSystem
        MaxWindowsShrinkMiB = $shrink
        SecureBoot = $secureBoot
        SystemDriveEncryption = $encryption
        FastStartupSetting = $fast
    } | Format-List
    $parts | Select-Object PartitionNumber,Type,@{Name='StartMiB';Expression={[math]::Round($_.Offset / 1MB, 2)}},@{Name='SizeMiB';Expression={[math]::Round($_.Size / 1MB, 2)}},IsSystem,IsBoot | Format-Table -AutoSize
    if ($encryption -ne 'Fully decrypted') {
        Write-Warning 'Confirm your BitLocker status and save your recovery key off the laptop before any changes. Never share the key.'
    }
    if ($secureBoot -ne 'Off') {
        Write-Warning 'This Nautical image requires Secure Boot off. Do not change firmware settings without a recovery plan.'
    }
    Write-Host 'No changes made. This report is not permission to erase or repartition a drive.'
}
