import contextlib
import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import acevo_ru as a


def sha(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
        return h.hexdigest()


def fake(path, table_size=32 * a.MIB, encrypted=True):
    # Минимальный искусственный пакет без игровых файлов.
    en = b"btnBack=BACK\r\nmainMenuDrive=DRIVE\r\n" * 30 + b"new=Future\r\n"
    files = {
        a.LOC + "en.loc": en,
        a.LOC + "cn.loc": "btnBack=返回".encode(),
        a.LOC + "fr.loc": b"btnBack=Retour",
        a.JS: '{"cn": "简体中文"}'.encode(),
        a.CSS: b"html {}",
        a.LOC + "cn_extra strings.loc": b"foo=bar",
        a.LOC + "en.cars.loc": b"x=A",
        a.LOC + "cn.cars.loc": b"x=B",
    }
    key = bytes.fromhex("c135117da921979f")

    def encode(v):
        return bytes(x ^ key[i % 8] for i, x in enumerate(v))

    with path.open("wb") as f:
        table = bytearray()
        for name in sorted(files, key=a.path_hash):
            raw = files[name]
            header = struct.pack(
                "<224sIHHQqq",
                name.encode(),
                0,
                256 if encrypted else 0,
                len(name),
                a.path_hash(name),
                len(raw),
                f.tell(),
            )
            f.write(encode(raw) if encrypted else raw)
            table.extend(encode(header))
        f.write(table)
        f.write(key * ((table_size - len(table)) // 8))


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name) / "Игра [0.10] & EVO!"
        self.game.mkdir()
        self.p = self.game / a.PACKAGE
        self.log = self.p.with_name("content.kspkg.acevo-ru.json")

    def call(self, act):
        with contextlib.redirect_stdout(io.StringIO()):
            a.run(self.p, act, True)

    def roundtrip(self, size, enc):
        fake(self.p, size * a.MIB, enc)
        before = sha(self.p)
        self.call("scan")
        self.assertEqual(sha(self.p), before)
        self.assertFalse(self.log.exists())
        self.call("install")
        after = sha(self.p)
        self.assertNotEqual(after, before)
        with self.p.open("rb") as f:
            pack = a.Pack(f)
            self.assertIn("btnBack=Назад".encode(), pack.get(a.LOC + "cn.loc"))
            self.assertIn(b"new=Future", pack.get(a.LOC + "cn.loc"))
            self.assertIn(b"btnBack=BACK", pack.get(a.LOC + "en.loc"))
            self.assertEqual(pack.get(a.LOC + "fr.loc"), b"btnBack=Retour")
            self.assertEqual(json.loads(pack.get(a.JS))["cn"], "Русский")
        self.call("install")
        self.call("verify")
        self.assertEqual(sha(self.p), after)
        self.call("restore")
        self.assertEqual(sha(self.p), before)
        self.assertFalse(self.log.exists())

    def test_64_encrypted(self):
        self.roundtrip(64, True)

    def test_32_clear(self):
        self.roundtrip(32, False)

    def test_partial(self):
        fake(self.p)
        before = sha(self.p)
        length = self.p.stat().st_size
        self.call("install")
        with self.p.open("r+b") as f:
            f.truncate(length + 12000)
        with self.assertRaises(a.Error):
            self.call("verify")
        self.call("restore")
        self.assertEqual(sha(self.p), before)

    def test_low_match(self):
        fake(self.p, encrypted=False)
        with self.p.open("r+b") as f:
            offset = a.Pack(f).files[a.LOC + "en.loc"].offset
            f.seek(offset)
            f.write(b"?" * 720)
        before = sha(self.p)
        with self.assertRaisesRegex(a.Error, "мало совпадений"):
            self.call("install")
        self.assertEqual(sha(self.p), before)
        self.assertFalse(self.log.exists())

    def test_cancel(self):
        fake(self.p)
        before = sha(self.p)
        with (
            patch("builtins.input", return_value="n"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            a.run(self.p, "install")
        self.assertEqual(sha(self.p), before)
        self.assertFalse(self.log.exists())

    def test_unknown_format(self):
        self.p.write_bytes(b"bad")
        with self.assertRaises(a.Error):
            self.call("install")
        self.assertEqual(self.p.read_bytes(), b"bad")

    def test_corruption(self):
        fake(self.p)
        self.call("install")
        with self.p.open("r+b") as f:
            f.seek(-6, 2)
            f.write(b"damage")
        before = sha(self.p)
        for act in ("verify", "restore", "install"):
            with self.assertRaises(a.Error):
                self.call(act)
        self.assertEqual(sha(self.p), before)

    def test_updated(self):
        fake(self.p)
        self.call("install")
        with self.p.open("ab") as f:
            f.write(b"update")
        before = sha(self.p)
        with self.assertRaises(a.Error):
            self.call("restore")
        self.assertEqual(sha(self.p), before)

    def test_write_failure(self):
        fake(self.p)
        before = sha(self.p)
        real = a.sync

        def fail(f):
            if f.name != str(self.log) and not getattr(fail, "failed", False):
                fail.failed = True
                raise OSError("write failure")
            real(f)

        with patch.object(a, "sync", fail), self.assertRaises(OSError):
            self.call("install")
        self.assertEqual(sha(self.p), before)
        self.assertFalse(self.log.exists())

    def test_steam(self):
        apps = self.game / "steamapps"
        apps.mkdir()
        lib = self.game / "Ещё одна библиотека"
        (apps / "libraryfolders.vdf").write_text(
            '"path" "' + str(lib).replace(chr(92), chr(92) * 2) + '"', encoding="utf-8"
        )
        self.assertIn(
            lib / "steamapps" / "common" / a.GAME / a.PACKAGE,
            list(a.steam_paths([self.game])),
        )

    def test_tokens_and_stale(self):
        en = b"k=Hi {0}\nx=OK\nz=Changed\n"
        tr = {
            "ui": {
                "k": {a.fingerprint("Hi {0}"): "Нет аргумента"},
                "x": {a.fingerprint("OK"): "Да"},
                "z": {"old": "нет"},
            },
            "extra": {},
        }
        data, counts = a.render(en, "ui", tr)
        self.assertEqual(counts, (1, 0, 2))
        self.assertEqual(data.decode(), "k=Hi {0}\r\nx=Да\r\nz=Changed\r\n")

    def test_catalog(self):
        tr = json.loads((a.HOME / "ru.json").read_text(encoding="utf8"))
        self.assertGreater(len(tr["ui"]), 2600)
        for name in ("ui", "tooltips", "poi"):
            for variants in tr[name].values():
                for h, v in variants.items():
                    self.assertRegex(h, r"^[a-f0-9]{12}$")
                    if v:
                        self.assertNotRegex(v, r"[\r\nぁ-ヿ一-龥]")
