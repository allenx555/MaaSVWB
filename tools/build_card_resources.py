"""Build an offline tracker resource pack from a sync_cards index and local PNGs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import tempfile
import zlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from PIL import Image, ImageOps

from sync_cards import INDEX, PROJECT_ROOT, generate_index
from battle_engine.models import CardCatalog
from battle_engine.repository import CardCatalogRepository
from card_data import build_tracker_catalog


RELEASES = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/tags"
SIZE = (120, 65)
MAX_INDEX = 4 * 1024 * 1024
MAX_PACK = 32 * 1024 * 1024
MAX_IMAGE = 64 * 1024
MAX_IMAGES = 10_000
MAX_ART_MAP = 512 * 1024


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _unique_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("资源包 JSON 存在重复字段")
    return fields


def _valid_label(value: str) -> bool:
    # Match the desktop's 128 UTF-16 code unit limit.
    return (isinstance(value, str) and bool(value.strip()) and len(value.encode("utf-16-le")) <= 256
            and not re.search(r"[\x00-\x1f\x7f-\x9f]", value))


def _read_index(raw: bytes) -> tuple[str, set[str]]:
    if len(raw) > MAX_INDEX:
        raise ValueError("index.json 超过 4 MiB")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    build_tracker_catalog(data, CardCatalog({}))
    if type(data["schema_version"]) is not int or not _valid_label(data["snapshot"]):
        raise ValueError("卡牌索引版本或快照无效")
    ids = set()
    for row in data["cards"]:
        if len(row["id"]) > 16 or row["base_cost"] > 2**31 - 1:
            raise ValueError("卡牌 ID 或费用超出桌面端范围")
        image_id = row.get("image_id")
        if not isinstance(image_id, str) or not re.fullmatch(r"[0-9]{1,16}", image_id):
            raise ValueError(f"无效的 image_id: {image_id!r}")
        ids.add(image_id)
    return data["snapshot"], ids


def _metadata(version: int, snapshot: str, art_version: str, image_count: int) -> dict:
    if type(version) is not int or not 0 < version < 2**63:
        raise ValueError("version 必须是正的 64 位有符号整数")
    if not _valid_label(art_version):
        raise ValueError("art_version 必须是非空的版本标识，最多 128 个字符")
    if not 1 <= image_count <= MAX_IMAGES:
        raise ValueError(f"匹配的卡图数量必须在 1 到 {MAX_IMAGES} 之间，实际为 {image_count}")
    return dict(schema_version=1, version=version, snapshot=snapshot,
                art_version=art_version, image_count=image_count)


def _find_png(directory: Path, image_id: str) -> Path | None:
    for folder in (directory, directory / "wizard2"):
        for name in (f"{image_id}_{image_id}.png", f"{image_id}.png"):
            path = folder / name
            if path.is_file():
                return path
    return None


def _shared_art(path: Path, ids: set[str]) -> dict[str, str]:
    # Wizard2 11.11.0's decoded rows are unnamed. Column 0 is CardResourceId,
    # column 2 references artwork reused by e.g. emblems and crystallized cards.
    rows = json.loads(path.read_bytes())
    refs: dict[str, str] = {}
    if not isinstance(rows, list):
        raise ValueError("CardResourceMaster 格式无效")
    for row in rows:
        if (not isinstance(row, list) or len(row) < 3
                or any(type(row[i]) is not int or not 0 < row[i] < 10**16 for i in (0, 2))
                or str(row[0]) in refs):
            raise ValueError("CardResourceMaster 存在重复 ID 或无效资源引用")
        refs[str(row[0])] = str(row[2])
    if not ids <= refs.keys():
        raise ValueError("CardResourceMaster 未覆盖当前索引，请检查快照版本")
    return refs


def _thumbnail(path: Path) -> bytes:
    with Image.open(path, formats=["PNG"]) as image:
        thumb = ImageOps.fit(image.convert("RGBA"), SIZE, Image.Resampling.LANCZOS)
        thumb.info.clear()
        buffer = io.BytesIO()
        thumb.save(buffer, "WEBP", quality=80)
        return buffer.getvalue()


def _write(archive: ZipFile, name: str, data: bytes, compression: int = ZIP_DEFLATED) -> None:
    # Fixed timestamps and attributes, independent of the host and local PNG metadata.
    entry = ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    archive.writestr(entry, data, compress_type=compression)


def _validate_archive(archive: ZipFile, expected_index: bytes | None) -> dict:
    entries = archive.infolist()
    names = set(archive.namelist())
    images = names - {"resource.json", "index.json", "art-map.json"}
    if (len(names) != len(entries) or not {"resource.json", "index.json"} <= names
            or any(e.filename != e.orig_filename or e.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                   for e in entries)
            or sum(e.file_size for e in entries) > 48 * 1024 * 1024):
        raise ValueError("资源包文件缺失、重复、解压后过大或格式不受支持")
    if archive.getinfo("index.json").file_size > MAX_INDEX or archive.getinfo("resource.json").file_size > 16 * 1024:
        raise ValueError("资源包的索引或清单过大")
    index = archive.read("index.json")
    if expected_index is not None and index != expected_index:
        raise ValueError("资源包中的 index.json 与安装索引不一致")
    snapshot, ids = _read_index(index)
    if "art-map.json" in names:
        if archive.getinfo("art-map.json").file_size > MAX_ART_MAP:
            raise ValueError("卡图映射过大")
        refs = json.loads(archive.read("art-map.json").decode("utf-8"), object_pairs_hook=_unique_fields)
        if (not isinstance(refs, dict) or not refs or not refs.keys() <= ids
                or any(not isinstance(target, str) or not re.fullmatch(r"[0-9]{1,16}", target)
                       or f"art/{target}.webp" not in images or f"art/{src}.webp" in images
                       for src, target in refs.items())):
            raise ValueError("无效的卡图映射")
        ids.update(refs.values())
    if not images <= {f"art/{i}.webp" for i in ids}:
        raise ValueError("资源包包含索引以外的文件")
    data = json.loads(archive.read("resource.json").decode("utf-8"), object_pairs_hook=_unique_fields)
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or type(data.get("image_count")) is not int
            or data != _metadata(data.get("version", 0), snapshot, data.get("art_version", ""), len(images))):
        raise ValueError("resource.json 与资源包内容不一致")
    for name in images:
        if archive.getinfo(name).file_size > MAX_IMAGE:
            raise ValueError(f"{name} 超过 64 KiB")
        raw = archive.read(name)
        if int.from_bytes(raw[4:8], "little") != len(raw) - 8:
            raise ValueError(f"卡图长度不符: {name}")
        with Image.open(io.BytesIO(raw), formats=["WEBP"]) as image:
            if image.size != SIZE or getattr(image, "is_animated", False):
                raise ValueError(f"卡图尺寸或格式不符合要求: {name}")
            image.load()
    return data


def manifest_for_pack(path: Path, *, expected_index: bytes | None = None) -> dict:
    """Reconstruct version.json from the exact bytes validated, without extracting the ZIP."""
    with path.open("rb") as file:
        raw = file.read(MAX_PACK + 1)
    if len(raw) > MAX_PACK:
        raise ValueError("cards.zip 超过 32 MiB")
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            resource = _validate_archive(archive, expected_index)
    except (BadZipFile, RuntimeError, EOFError, zlib.error, Image.DecompressionBombError) as error:
        raise ValueError(f"卡牌资源包损坏: {error}") from error
    return dict(resource, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                url=f"{RELEASES}/cards-{resource['version']}/cards.zip")


def build_pack(index: Path, art_dir: Path, art_version: str, version: int, output_dir: Path,
               *, resource_master: Path | None = None) -> tuple[dict, int]:
    """Return the published metadata and the number of unmatched distinct image IDs."""
    raw = index.read_bytes()
    snapshot, ids = _read_index(raw)
    if not art_dir.is_dir():
        raise ValueError(f"本地卡图目录不存在: {art_dir}")
    refs = _shared_art(resource_master, ids) if resource_master else {}
    matches: dict[str, Path] = {}
    aliases: dict[str, str] = {}
    missing = 0
    for image_id in sorted(ids):
        target = image_id
        path = _find_png(art_dir, image_id)
        if path is None and refs.get(image_id, image_id) != image_id:
            target = refs[image_id]
            path = _find_png(art_dir, target)
        if path is None:
            missing += 1
            continue
        matches[target] = path
        if target != image_id:
            aliases[image_id] = target
    resource = _metadata(version, snapshot, art_version, len(matches))
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_dir) as tmp:
        pack = Path(tmp) / "cards.zip"
        manifest = Path(tmp) / "version.json"
        with ZipFile(pack, "w") as archive:
            _write(archive, "index.json", raw)
            _write(archive, "resource.json", _json_bytes(resource))
            if aliases:
                _write(archive, "art-map.json", _json_bytes(aliases))
            for image_id, path in sorted(matches.items()):
                _write(archive, f"art/{image_id}.webp", _thumbnail(path), ZIP_STORED)
        metadata = manifest_for_pack(pack, expected_index=raw)
        manifest.write_bytes(_json_bytes(metadata))
        pack.replace(output_dir / pack.name)
        manifest.replace(output_dir / manifest.name)
    return metadata, missing


def main() -> None:
    parser = argparse.ArgumentParser(description="使用记牌器索引和本地 PNG 生成 cards.zip 和 version.json")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--index", type=Path, default=INDEX, help="tools/sync_cards.py 生成的索引")
    source.add_argument("--svwb-data", type=Path, help="从 SVWBData 和同版 CSV 构建索引，不改工作区索引")
    parser.add_argument("--variants", type=Path, help="与 --svwb-data 配套的 card_variants.csv")
    parser.add_argument("--art-dir", type=Path, required=True, help="本地 PNG 或其 wizard2 父目录")
    parser.add_argument("--resource-master", type=Path, help="同版 CardResourceMaster.json，补充共用卡图")
    parser.add_argument("--art-version", required=True, help="原始卡图版本，例如 11.11.0")
    parser.add_argument("--version", type=int, required=True, help="递增资源版本号，例如 2026122801")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        if bool(args.svwb_data) != bool(args.variants):
            parser.error("--svwb-data 与 --variants 必须配套使用")
        with tempfile.TemporaryDirectory() as temp:
            index = args.index
            master = args.resource_master
            if args.svwb_data:
                battle = CardCatalogRepository.for_project(PROJECT_ROOT).load()
                data = generate_index(args.svwb_data, args.variants, battle)
                sibling = args.variants.parent / "tables" / "CardResourceMaster.json"
                if master is None and sibling.is_file():
                    master = sibling
                index = Path(temp) / "index.json"
                index.write_bytes((json.dumps(data, ensure_ascii=False, indent=4) + "\n").encode("utf-8"))
            metadata, missing = build_pack(index, args.art_dir, args.art_version, args.version, args.output_dir,
                                           resource_master=master)
    except (OSError, KeyError, ValueError, csv.Error, BadZipFile, Image.DecompressionBombError) as error:
        parser.error(str(error))
    print(f"{metadata['snapshot']} · 卡图版本 {metadata['art_version']} · "
          f"已打包 {metadata['image_count']} 张，缺失 {missing} 个图片 ID · {metadata['bytes']} 字节")
    print(f"{args.output_dir / 'cards.zip'} · SHA-256 {metadata['sha256']}")
    print(args.output_dir / "version.json")


if __name__ == "__main__":
    main()
