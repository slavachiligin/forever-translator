"""Собрать dist/ForeverTranslatorSetup.exe из уже собранного архива dist/ForeverTranslator.zip.

    python installer/build_setup.py <версия>
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STAGE = os.path.join(ROOT, "build", "installer")
version = sys.argv[1]
os.makedirs(STAGE, exist_ok=True)
shutil.copyfile(os.path.join(ROOT, "dist", "ForeverTranslator.zip"), os.path.join(STAGE, "payload.zip"))
with open(os.path.join(STAGE, "payload_version.txt"), "w", encoding="utf-8") as fh:
    fh.write(version)
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", os.path.join(ROOT, "dist"),
                "--workpath", os.path.join(STAGE, "work"), os.path.join(ROOT, "installer", "setup.spec")], check=True)
out = os.path.join(ROOT, "dist", "ForeverTranslatorSetup.exe")
print(f"установщик: {out} ({os.path.getsize(out) / 1e6:.1f} МБ)")
