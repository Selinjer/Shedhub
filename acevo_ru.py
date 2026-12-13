"""Неофициальный русификатор Assetto Corsa EVO. Python 3.9+, без зависимостей."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

HOME = Path(__file__).resolve().parent
PACKAGE = "content.kspkg"
GAME = "Assetto Corsa EVO"
LOC = "uiresources\\localization\\"
JS = r"uiresources\js\components.js"
CSS = r"uiresources\css\uicomponents.css"
MARK = b"ACEVO-RU/1\x00"
KEY = bytes.fromhex("c135117da921979f")
MIB = 1 << 20
TABLES = (64 * MIB, 32 * MIB)
ENTRY = 256
TOKEN = re.compile(r"{[^{}]*}|<[^>]+>|%(?:\d+\$)?[-+#0-9.]*[sdiufg]|\\[nrt]|v\$")


class Error(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Error(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def xor(data):
    mask = (KEY * ((len(data) + 7) // 8))[: len(data)]
    return (int.from_bytes(data, "little") ^ int.from_bytes(mask, "little")).to_bytes(
        len(data), "little"
    )


def path_hash(name):
    h = 0xCBF29CE484222325
    for c in name.lower().replace("/", "\\").encode("utf-16le"):
        h = ((h ^ c) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def read(f, pos, size):
    f.seek(pos)
    data = f.read(size)
    require(len(data) == size, "Неполное чтение пакета.")
    return data


@dataclass
class Entry:
    index: int
    flags: int
    size: int
    offset: int

    def convert(self, data):
        return xor(data) if self.flags & 0x100 else data


class Pack:
    """Читаем только индекс и нужные ресурсы. См. licenses/ и README."""

    def __init__(self, f, length=None):
        self.f = f
        self.length = f.seek(0, 2) if length is None else length
        for size in TABLES:
            if self.length < size:
                continue
            raw = xor(read(f, self.length - size, ENTRY))
            n, h = struct.unpack_from("<HQ", raw, 0xE6)
            if (
                0 < n <= 224
                and raw[:n].isascii()
                and h == path_hash(raw[:n].decode("ascii"))
            ):
                break
        else:
            raise Error("Индекс KSPKG не распознан. Проверьте путь и версию игры.")
        self.start = self.length - size
        self.table = read(f, self.start, size)
        self.files = {}
        for i in range(0, size, ENTRY):
            raw = xor(self.table[i : i + ENTRY])
            flags, n, h, length, offset = struct.unpack_from("<HHQqq", raw, 0xE4)
            if not h:
                break
            name = raw[:n].decode("ascii", "replace").lower().replace("/", "\\")
            if not (name.startswith(LOC) or name in (CSS, JS)):
                continue
            if flags & 1:
                continue
            require(
                n <= 224
                and h == path_hash(name)
                and name not in self.files
                and 0 <= length <= 32 * MIB
                and 0 <= offset <= self.start - length
                and flags in (0, 256),
                "Неизвестная структура ресурса " + name,
            )
            self.files[name] = Entry(i, flags, length, offset)
        require(
            all(LOC + k + ".loc" in self.files for k in ("en", "cn")),
            "Не найдены en.loc и cn.loc. Эта сборка не поддерживается.",
        )

    def get(self, name):
        e = self.files[name]
        return e.convert(read(self.f, e.offset, e.size))

    def appendage(self, changes):
        table = bytearray(self.table)
        data = bytearray(MARK)
        for name, value in changes.items():
            e = self.files[name]
            pos = e.index + 0xF0
            table[pos : pos + 16] = xor(
                struct.pack("<qq", len(value), self.length + len(data))
            )
            data.extend(e.convert(value))
        data.extend(table)
        return data


def render(data, section, tr):
    text = data.decode("utf-8")
    rows = text.replace("\r\n", "\n").split("\n")
    changed = kept = unknown = 0
    keys = set()
    for i, row in enumerate(rows):
        k, sep, source = row.partition("=")
        if not sep or not k or k.lstrip().startswith("#"):
            continue
        key = k.lstrip("\ufeff")
        keys.add(key)
        h = fingerprint(source)
        lookup = tr[section] if section == "cars" else tr[section].get(key, {})
        if h not in lookup:
            unknown += 1
            continue
        ru = lookup[h]
        if ru is None or ru == source:
            kept += 1
        elif (
            "\n" in ru
            or "\r" in ru
            or sorted(TOKEN.findall(ru)) != sorted(TOKEN.findall(source))
        ):
            unknown += 1
        else:
            rows[i] = k + "=" + ru
            changed += 1
    if section == "ui":
        for k, v in tr["extra"].items():
            if k not in keys:
                rows.append(k + "=" + v)
    return ("\r\n".join(rows).rstrip("\r\n") + "\r\n").encode(), (
        changed,
        kept,
        unknown,
    )


def plan(p, tr):
    changes = {}
    for section, suffix in (
        ("ui", ".loc"),
        ("tooltips", ".tooltips.loc"),
        ("cars", ".cars.loc"),
        ("cars", ".cars.release.loc"),
        ("poi", ".poi.loc"),
    ):
        en, cn = (LOC + lang + suffix for lang in ("en", "cn"))
        if cn not in p.files:
            continue
        if suffix == ".cars.release.loc" and en not in p.files:
            en = LOC + "en.cars.loc"
        require(en in p.files, "Нет английского источника для " + cn)
        old = p.get(cn)
        require(
            b"# acevo-ru" not in old
            and not re.search("[ぁ-ヿА-Яа-я]{4}", old.decode("utf-8")),
            "Похоже, уже есть сторонний перевод. Сначала восстановите оригинал.",
        )
        data, (n, same, miss) = render(p.get(en), section, tr)
        print(
            f"  {en[len(LOC) :]:24} перевод {n}, без изменений {same}, пропущено {miss}"
        )
        if section == "ui":
            require(
                n >= 50 and n + same >= (n + same + miss) * 0.50,
                "Слишком мало совпадений с версией 0.10.x. Запись отменена.",
            )
            data += b"# acevo-ru\r\n"
        changes[cn] = data
    extra = LOC + "cn_extra strings.loc"
    if extra in p.files:
        changes[extra] = b"# acevo-ru\r\n"
    en, cn = [LOC + "freeroam\\welcome." + lang + ".loc" for lang in ("en", "cn")]
    if en in p.files and cn in p.files:
        source = p.get(en).decode().replace("\r\n", "\n")
        val = tr["welcome"].get(fingerprint(source), source)
        changes[cn] = val.replace("\n", "\r\n").encode()
    if JS in p.files:
        js = p.get(JS)
        pattern = rb'("cn"\s*:\s*")' + "简体中文".encode() + b'"'
        if len(re.findall(pattern, js)) == 1:
            changes[JS] = re.sub(pattern, lambda m: m[1] + 'Русский"'.encode(), js)
    if CSS in p.files:
        css = p.get(CSS)
        require(b"/* ja-fix" not in css, "Сначала удалите японский патч.")
        # В ряде заголовков задан шрифт без кириллицы. Добавляем резервный
        # шрифт к этим семействам, сохраняя исходный шрифт первым.
        css = re.sub(
            rb"""(font-family:\s*['"]?rajdhani(?:-mono)?['"]?)(?=\s*(?:!important\s*)?;)""",
            rb"""\1,'noto','Arial',sans-serif""",
            css,
            flags=re.IGNORECASE,
        )
        changes[CSS] = (
            css
            + b"""
/* acevo-ru: Cyrillic fallback for the cn slot */
html[lang="cn"] body,html[lang="cn"] button,html[lang="cn"] input,
html[lang="cn"] select,html[lang="cn"] textarea,html[lang="cn"] ks-btnbasic{
 font-family:'noto','Arial',sans-serif!important}
html[lang="cn"] ks-page-main #panelMenu ks-btnbasic,
html[lang="cn"] ks-page-academy #panelMenu ks-btnbasic{
 padding-left:.45rem;padding-right:.45rem;white-space:nowrap}
"""
        )
    print(
        "  Выберите язык в игре —",
        "Русский" if JS in changes else "简体中文 (упрощённый китайский)",
    )
    return changes


def steam_paths(roots):
    for root in roots:
        libs = [root]
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            txt = vdf.read_text(encoding="utf-8", errors="replace")
            libs += [
                Path(v.replace("\\\\", "\\"))
                for v in re.findall(r'"path"\s+"([^"]+)"', txt, re.IGNORECASE)
            ]
        for lib in libs:
            apps = lib / "steamapps"
            manifest = apps / "appmanifest_3058630.acf"
            folder = GAME
            if manifest.is_file():
                m = re.search(
                    r'"installdir"\s+"([^"\\/]+)"',
                    manifest.read_text(encoding="utf-8", errors="replace"),
                )
                if m and m[1] not in (".", ".."):
                    folder = m[1]
            yield apps / "common" / folder / PACKAGE


def detect():
    roots = []
    if os.name == "nt":
        import winreg as reg

        for hive, key, value in [
            (reg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (
                reg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\WOW6432Node\Valve\Steam",
                "InstallPath",
            ),
        ]:
            try:
                with reg.OpenKey(hive, key) as k:
                    roots.append(Path(reg.QueryValueEx(k, value)[0]))
            except OSError:
                pass
        roots.extend(
            Path(os.environ[x]) / "Steam"
            for x in ("ProgramFiles(x86)", "ProgramFiles")
            if x in os.environ
        )
    return list(
        dict.fromkeys(
            p.resolve()
            for p in [HOME / PACKAGE, HOME.parent / PACKAGE, *steam_paths(roots)]
            if p.is_file()
        )
    )


@contextmanager
def opened(path, write):
    if write and os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes as w

        exe = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
        out = subprocess.check_output([str(exe), "/FO", "CSV", "/NH"]).lower()
        require(
            b"assettocorsaevo.exe" not in out and b"acevo.exe" not in out,
            "Закройте игру.",
        )
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [
            w.LPCWSTR,
            w.DWORD,
            w.DWORD,
            w.LPVOID,
            w.DWORD,
            w.DWORD,
            w.HANDLE,
        ]
        create.restype = w.HANDLE
        handle = create(str(path), 0xC0000000, 0, None, 3, 0x80, None)
        if handle == w.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
        f = os.fdopen(fd, "r+b")
    else:
        f = path.open("r+b" if write else "rb")
        if write:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with f:
        yield f


def sync(f):
    f.flush()
    os.fsync(f.fileno())


def validate(f, info):
    """Разрешаем откат только при совпадении старого индекса и добавленных байтов."""
    length, size = info["original"], info["added"]
    actual = f.seek(0, 2)
    require(
        type(length) is int
        and type(size) is int
        and length >= min(TABLES)
        and 0 < size <= 256 * MIB
        and length <= actual <= length + size,
        "Размер изменился. Возможно, игра обновлена. Откат заблокирован.",
    )
    base = Pack(f, length)
    require(
        digest(base.table) == info["index"]
        and digest(base.get(LOC + "en.loc")) == info["english"],
        "Изменились файлы игры. Откат заблокирован.",
    )
    if actual == length:
        return "original"
    suffix = read(f, length, actual - length)
    if actual < length + size and suffix.startswith(MARK):
        # При потере питания разрешён только точный префикс этой же сборки.
        tr = json.loads((HOME / "ru.json").read_text(encoding="utf-8"))
        expected = base.appendage(plan(base, tr))
        if (
            len(expected) == size
            and digest(expected) == info["suffix"]
            and expected.startswith(suffix)
        ):
            return "partial"
    require(
        suffix.startswith(MARK)
        and digest(suffix) == info["suffix"]
        and actual == length + size,
        "Дополнение повреждено или запись прервалась. Автоматический откат заблокирован.",
    )
    now = Pack(f)
    require(
        all(digest(now.get(k)) == v for k, v in info["files"].items()),
        "Проверка перевода не пройдена.",
    )
    return "installed"


def confirm(yes, message):
    return yes or input(message + " [y/д/N] ").strip().lower() in ("y", "д", "да")


def run(path, action, yes=False):
    require(
        path.is_file() and path.name.lower() == PACKAGE,
        "Укажите content.kspkg или папку с ним.",
    )
    print("Пакет —", path)
    backup = path.with_name("content.kspkg.acevo-ru.json")
    with opened(path, action in ("install", "restore")) as f:
        if backup.exists():
            info = json.loads(backup.read_text(encoding="utf-8"))
            state = validate(f, info)
            if state in ("installed", "partial"):
                if state == "partial":
                    require(
                        action == "restore",
                        "Запись прервана. Выберите откат и повторите установку.",
                    )
                    print(
                        "Найдена незавершённая запись. Содержимое совпало с началом патча."
                    )
                else:
                    print("Русификатор установлен. Проверка SHA-256 пройдена.")
                    if action != "restore":
                        return
                if not confirm(yes, "Вернуть исходный пакет?"):
                    return
                f.truncate(info["original"])
                sync(f)
                require(validate(f, info) == "original", "Сбой отката.")
            else:
                print(
                    "Найден исходный пакет и старый журнал. Для очистки выберите откат."
                )
                if action != "restore":
                    require(action == "scan", "Перевод не установлен.")
                    return
            backup.unlink()
            print("Исходный пакет восстановлен.")
            return
        require(action not in ("restore", "verify"), "Журнал установки не найден.")
        p = Pack(f)
        changes = plan(p, json.loads((HOME / "ru.json").read_text(encoding="utf-8")))
        extra = p.appendage(changes)
        print(
            f"  Добавится {len(extra) / MIB:.1f} МиБ. Исходные ресурсы остаются в пакете."
        )
        if action == "scan":
            print("Анализ завершён без записи.")
            return
        require(
            shutil.disk_usage(path.parent).free > len(extra) + 8 * MIB,
            "Мало места на диске.",
        )
        print(
            "Тестовая версия. Сохраните копию content.kspkg. Откатите перед обновлением или игрой по сети."
        )
        if not confirm(
            yes, "Игра должна быть закрыта. Заменить китайский язык русским?"
        ):
            return
        info = {
            "original": p.length,
            "added": len(extra),
            "index": digest(p.table),
            "suffix": digest(extra),
            "english": digest(p.get(LOC + "en.loc")),
            "files": {k: digest(v) for k, v in changes.items()},
        }
        with backup.open("x", encoding="utf-8") as log:
            json.dump(info, log, indent=2)
            sync(log)
        require(
            json.loads(backup.read_text(encoding="utf-8")) == info,
            "Не удалось проверить журнал.",
        )
        require(f.seek(0, 2) == p.length, "Пакет изменился до записи.")
        try:
            require(f.write(extra) == len(extra), "Запись неполная.")
            sync(f)
            require(validate(f, info) == "installed", "Ошибка проверки.")
        except BaseException:
            f.truncate(p.length)
            sync(f)
            if validate(f, info) == "original":
                backup.unlink()
            raise
        print("Установлено и проверено. Не удаляйте журнал", backup.name)


def main():
    # Windows может выбрать системную кодировку для перенаправленного вывода.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        choices=("scan", "install", "verify", "restore", "menu"),
        default="menu",
    )
    parser.add_argument("--game", type=Path)
    parser.add_argument("--yes", action="store_true", help="без запроса подтверждения")
    args = parser.parse_args()
    path = args.game
    if path is None:
        paths = detect()
        if len(paths) == 1:
            path = paths[0]
        if args.action == "menu" or not path:
            for i, p in enumerate(paths, 1):
                print(i, p)
            answer = (
                input(
                    "Папка игры или номер из списка"
                    + (" (Enter — первая)" if paths else "")
                    + " > "
                )
                .strip()
                .strip('"')
            )
            if not answer and paths:
                answer = "1"
            require(answer, "Путь не выбран.")
            path = (
                paths[int(answer) - 1]
                if answer.isdigit() and 1 <= int(answer) <= len(paths)
                else Path(answer)
            )
    if path.is_dir():
        path /= PACKAGE
    action = args.action
    if action == "menu":
        print("\nAssetto Corsa EVO 0.10.x  /  Русский перевод  /  тестовая версия")
        print(
            "1  Анализ без записи\n2  Установить\n3  Проверить перевод\n4  Откатить\n0  Выход"
        )
        action = {"1": "scan", "2": "install", "3": "verify", "4": "restore"}.get(
            input("> ").strip()
        )
        if not action:
            return
    run(path.resolve(), action, args.yes)


if __name__ == "__main__":
    try:
        main()
    except (
        Error,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit("Ошибка — " + str(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Отменено.")
