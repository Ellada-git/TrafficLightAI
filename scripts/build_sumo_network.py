from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = PROJECT_ROOT / "data" / "sumo"

def find_netconvert() -> str | None:
    name = "netconvert.exe" if os.name == "nt" else "netconvert"
    sumo_home = os.environ.get("SUMO_HOME")
    if sumo_home and (Path(sumo_home) / "bin" / name).is_file():
        return str(Path(sumo_home) / "bin" / name)
    found = shutil.which("netconvert")
    if found:
        return found
    spec = importlib.util.find_spec("sumo")
    if spec is not None and spec.origin:
        candidate = Path(spec.origin).parent / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return None

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="каталог с файлами")
    parser.add_argument("--prefix", default="demo", help="общая часть имён файлов")
    args = parser.parse_args()

    directory: Path = args.dir.resolve()
    sources = {
        "-n": f"{args.prefix}.nod.xml",
        "-e": f"{args.prefix}.edg.xml",
        "-x": f"{args.prefix}.con.xml",
        "-i": f"{args.prefix}.tll.xml",
    }
    missing = [name for name in sources.values() if not (directory / name).is_file()]
    if missing:
        print(f"В каталоге {directory} нет файлов: {', '.join(missing)}")
        return 1
    netconvert = find_netconvert()
    if netconvert is None:
        print("Не найден netconvert: установите SUMO или выполните pip install eclipse-sumo.")
        return 1

    output = f"{args.prefix}.net.xml"
    command = [netconvert]
    for option, name in sources.items():
        command += [option, name]
    command += ["--no-turnarounds", "true", "-o", output]

    result = subprocess.run(command, cwd=directory, check=False)
    if result.returncode != 0:
        print("netconvert завершился с ошибкой.")
        return result.returncode
    print(f"Сеть собрана: {directory / output}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())