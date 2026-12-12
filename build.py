"""Сборка переносимого ZIP. Образ Python сверяется с контрольной суммой python.org."""

import hashlib
import io
import sys
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
URL = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip"
SHA = "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0"


def build(runtime):
    if hashlib.sha256(runtime).hexdigest() != SHA:
        raise ValueError("Контрольная сумма Python не совпадает.")
    output = ROOT / "dist" / "ACEVO-RU-Windows.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(io.BytesIO(runtime)) as py, ZipFile(output, "w", ZIP_DEFLATED) as z:
        for name in ["ACEVO-RU.bat", "acevo_ru.py", "README.md", "LICENSE", "ru.json"]:
            z.write(ROOT / name, "ACEVO-RU/" + name)
        for path in sorted((ROOT / "licenses").glob("*.txt")):
            z.write(path, "ACEVO-RU/licenses/" + path.name)
        for name in py.namelist():
            z.writestr("ACEVO-RU/runtime/" + name, py.read(name))
    print(output)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        build(Path(sys.argv[1]).read_bytes())
    else:
        with urlopen(URL, timeout=60) as res:
            build(res.read())
