from pathlib import Path

import json
import os
import shutil
import sys
from importlib.metadata import PackageNotFoundError, distribution

from setup_ocr import ensure_ocr_model
from generate_interface import build_interface


working_dir = Path(__file__).parent.parent.resolve()
install_path = working_dir / Path("install")
version = len(sys.argv) > 1 and sys.argv[1] or "v0.0.1"


def install_cards() -> None:
    # Never copy a local art directory. Only an explicitly supplied, matching
    # resource pack may accompany the standalone index.
    index = working_dir / "assets" / "cards" / "index.json"
    target = install_path / "cards"
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "cards.zip"
    pack = os.environ.get("MAASVWB_CARD_PACK")
    if pack:
        from build_card_resources import manifest_for_pack

        source = Path(pack)
        manifest_for_pack(source, expected_index=index.read_bytes())
        shutil.copy2(source, archive)
    else:
        archive.unlink(missing_ok=True)
    shutil.copy2(index, target / "index.json")


def install_resource():

    ensure_ocr_model()

    shutil.copytree(
        working_dir / "assets" / "resource",
        install_path / "resource",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        working_dir / "assets" / "catalog",
        install_path / "catalog",
        dirs_exist_ok=True,
    )
    shutil.copytree(
        working_dir / "assets" / "battle",
        install_path / "battle",
        dirs_exist_ok=True,
    )
    (install_path / "battle" / "profiles").mkdir(parents=True, exist_ok=True)
    install_cards()

    interface = build_interface()
    interface["version"] = version
    interface["agent"] = {
        "child_exec": "./runtime/MaaSVWB.Agent.exe",
        "child_args": [],
    }

    with open(install_path / "interface.json", "w", encoding="utf-8") as f:
        json.dump(interface, f, ensure_ascii=False, indent=4)
        f.write("\n")


def install_chores():
    shutil.copy2(
        working_dir / "assets" / "icon.png",
        install_path / "icon.png",
    )
    shutil.copy2(
        working_dir / "docs" / "release" / "README.md",
        install_path / "README.md",
    )
    shutil.copy2(
        working_dir / "LICENSE",
        install_path,
    )
    licenses_path = install_path / "licenses"
    licenses_path.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        working_dir / "docs" / "release" / "THIRD_PARTY_NOTICES.md",
        licenses_path / "THIRD_PARTY_NOTICES.md",
    )
    copy_distribution_license(
        "maafw",
        ".dist-info/licenses/LICENSE.md",
        licenses_path / "MaaFramework-LGPL-3.0.md",
    )
    copy_distribution_license(
        "MaaAgentBinary",
        ".dist-info/LICENSE",
        licenses_path / "MaaAgentBinary-AGPL-3.0.txt",
    )
    copy_distribution_license(
        "Pillow",
        ".dist-info/licenses/LICENSE",
        licenses_path / "Pillow-LICENSE.txt",
    )
    copy_distribution_license(
        "numpy",
        ".dist-info/licenses/LICENSE.txt",
        licenses_path / "NumPy-LICENSE.txt",
    )
    copy_distribution_license(
        "pyinstaller",
        ".dist-info/COPYING.txt",
        licenses_path / "PyInstaller-COPYING.txt",
    )

    if sys.platform == "win32":
        copy_distribution_license(
            "comtypes",
            ".dist-info/licenses/LICENSE.txt",
            licenses_path / "comtypes-LICENSE.txt",
        )
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, licenses_path / "Python-LICENSE.txt")


def copy_distribution_license(
    package: str,
    expected_path: str,
    destination: Path,
) -> None:
    try:
        package_distribution = distribution(package)
    except PackageNotFoundError as exception:
        raise RuntimeError(
            f"Missing packaged dependency for license collection: {package}"
        ) from exception

    normalized_expected = expected_path.replace("\\", "/").lower()
    source = next(
        (
            package_distribution.locate_file(file)
            for file in package_distribution.files or []
            if str(file).replace("\\", "/").lower().endswith(normalized_expected)
        ),
        None,
    )
    source_path = Path(str(source)) if source is not None else None
    if source_path is None or not source_path.is_file():
        raise RuntimeError(f"License file is missing from {package}: {expected_path}")
    shutil.copy2(source_path, destination)


if __name__ == "__main__":
    install_resource()
    install_chores()

    print(f"Install to {install_path} successfully.")
