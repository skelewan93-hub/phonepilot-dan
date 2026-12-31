"""Adds classes.dex (produced by d8) into the resource-only APK produced by aapt2 link."""
import sys
import zipfile

src_apk, dex_path, out_apk = sys.argv[1], sys.argv[2], sys.argv[3]

with zipfile.ZipFile(src_apk) as zin, zipfile.ZipFile(out_apk, "w") as zout:
    for item in zin.infolist():
        if item.filename == "classes.dex":
            continue
        zout.writestr(item, zin.read(item.filename))
    zout.write(dex_path, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)

print("packed", out_apk)
