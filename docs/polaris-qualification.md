# Polaris hardware qualification · Desktop 0.1.0-24

The owner reported that the final desktop checklist passed on the dedicated Ryzen 5 9600X and RTX 5060 Ti workstation. This is a user report. No new raw hardware logs or timings were supplied. The [earlier hardware report](preview17-hardware.md) covers build 21.

## Image under test

- Source revision [3a148f6](https://github.com/hishmish-md/Nautical/tree/3a148f644b42c458408fe708da39e88c9748587a)
- File `nautical-0.1.0-desktop-x86_64.iso`, 6,093,922,304 bytes
- SHA-256 `9c67d8c4e5d8e75f613bd60bc7f73ff1597d32e4764d31c751bb29d1c61c4c36`
- Signing key `6B8C60CC7160056619ED750CE2E11BBAD7624097`
- [Private GitHub draft with numbered parts, signatures, checksums and inventories](https://github.com/hishmish-md/Nautical/releases/tag/untagged-a33cffa24e966690e231)

## Evidence

| Check | Result |
|---|---|
| Build logs | 181 automated tests passed. Art checks ran separately. |
| UEFI guest | Build 24 desktop packages started through the later build 26 installer. Five quick diagnostics passed. |
| Owner’s desktop checklist | Reported pass across install, boot, everyday use, visuals, shortcuts, graphics, local models and voice, updates, suspend, LTS and snapshot boots, and separate-drive coexistence. |

The owner’s pass does not establish a shared-disk or encrypted installation result. The [historical VM model-loading report](https://github.com/hishmish-md/Nautical/issues/1) remains a separate case.

## Publication decision

Keep the signed ISO private. Publication of a binary distribution still needs corresponding sources, license and notice review for both live and target packages. Keep the release key private and distribute only its public export. The original NVIDIA defaults in build 24 disable Firefox decoder isolation. See the [opt-out](preview17.md#before-using-physical-hardware).

The exported source changes the decoder defaults and removes private material. Test the resulting image separately before claiming hardware qualification. Do not overwrite or relabel the archived image.
