# PyInstaller: one folder with two programs. WoWRunReports.exe has no console window, wrr.exe is for the terminal.
import os
import re

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                 VarStruct, VSVersionInfo)

root = os.path.dirname(SPECPATH)
package = os.path.join(root, "wow_run_reports")
with open(os.path.join(package, "__init__.py"), encoding="utf-8") as f:
    version = re.search(r'__version__ = "([\d.]+)"', f.read())[1]
numbers = (*map(int, version.split(".")), 0)


def about(file):
    texts = {"CompanyName": "Mayfair Labs", "FileDescription": "WoW run reports", "ProductName": "WoW run reports",
             "FileVersion": version, "ProductVersion": version, "InternalName": file, "OriginalFilename": file + ".exe"}
    return VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
                         kids=[StringFileInfo([StringTable("040904B0", [StringStruct(*t) for t in texts.items()])]),
                               VarFileInfo([VarStruct("Translation", [0x409, 1200])])])


a = Analysis([os.path.join(root, "wrr.py")], pathex=[root],
             datas=[(os.path.join(root, "rules", "*.md"), "rules"), (os.path.join(package, "brand"), "wow_run_reports/brand")])
pyz = PYZ(a.pure)
programs = [EXE(pyz, a.scripts, exclude_binaries=True, name=name, console=console, upx=False, version=about(name),
                icon=os.path.join(package, "brand", "app.ico"))
            for name, console in (("WoWRunReports", False), ("wrr", True))]
COLLECT(*programs, a.binaries, a.datas, name="WoWRunReports", upx=False)
