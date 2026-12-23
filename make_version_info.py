"""Writes version_info.txt for PyInstaller (--version-file): company, product, version and description in the exe.
Unsigned exes WITHOUT this information look more suspicious to antivirus heuristics (v3.5.9, Malwarebytes "Malware.AI")."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
out_dir = sys.argv[1] if len(sys.argv) > 1 else HERE
src = open(os.path.join(HERE, "app_ui.py"), encoding="utf-8").read()
ver = re.search(r'APP_VERSION\s*=\s*"v?([\d.]+)"', src).group(1)
nums = [int(x) for x in ver.split(".")] + [0, 0, 0]
t = tuple(nums[:4])
open(os.path.join(out_dir, "version_info.txt"), "w", encoding="utf-8").write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'SpawnItems'),
      StringStruct('FileDescription', 'SweetSpot Tuner - finds stable undervolt and memory settings for AMD RDNA 2, 3 and 4 cards'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'SweetSpot'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 SpawnItems - MIT License'),
      StringStruct('OriginalFilename', 'SweetSpot.exe'),
      StringStruct('ProductName', 'SweetSpot Tuner'),
      StringStruct('ProductVersion', '{ver}'),
      StringStruct('Comments', 'Open source: https://gitlab.com/spawnitems-group/sweetspot-tuner')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
print("version_info.txt", ver)

# v3.5.32: version information + SpawnItems icon for the three C++ tools too (Windows "Details" tab, SmartScreen, and
# code signing via SignPath needs the product name / version in every signed file). Build_Windows.bat compiles them
# with rc.exe and links the .res into each exe.
TOOLS = {
    "rdna4_adlx_bridge": "SweetSpot Tuner - AMD ADLX bridge (tuning values, telemetry)",
    "rdna4_stress": "SweetSpot Tuner - GPU stability test engine (Vulkan, counts wrong results)",
    "rdna4_aiprobe": "SweetSpot Tuner - AI test (AMD hipBLASLt FP16 / FP8 / INT8)",
}
vstr = ",".join(str(x) for x in t)
for name, desc in TOOLS.items():
    rc = f"""#include <winver.h>
1 ICON "assets\\spawnitems.ico"
VS_VERSION_INFO VERSIONINFO
FILEVERSION {vstr}
PRODUCTVERSION {vstr}
FILEOS VOS_NT_WINDOWS32
FILETYPE VFT_APP
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904B0"
    BEGIN
      VALUE "CompanyName", "SpawnItems"
      VALUE "FileDescription", "{desc}"
      VALUE "FileVersion", "{ver}"
      VALUE "InternalName", "{name}"
      VALUE "LegalCopyright", "Copyright (c) 2026 SpawnItems - MIT License"
      VALUE "OriginalFilename", "{name}.exe"
      VALUE "ProductName", "SweetSpot Tuner"
      VALUE "ProductVersion", "{ver}"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
"""
    open(os.path.join(out_dir, name + ".rc"), "w", encoding="utf-8").write(rc)
print("rc files", ", ".join(TOOLS))
