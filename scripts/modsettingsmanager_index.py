"""从公开 Release 采集 Mod Settings 版本与游戏语言更新日志。"""
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zipfile

from update_index import download, publication_time

REPOSITORY = 'CH3NGY2/Overcooked-2-ModSettings'
PACKAGE_PREFIX = 'OC2ModSettings-'
RELEASE_LIMIT = 2
MAX_PACKAGE_BYTES = 25 * 1024 * 1024
MAX_DLL_BYTES = 16 * 1024 * 1024
LANGUAGE_HEADINGS = {
    'English': 'en-us',
    'Deutsch': 'de',
    'Français': 'fr',
    'Italiano': 'it',
    '한국어': 'ko-kr',
    'Español (España)': 'es',
    '简体中文': 'zh-cn',
    '繁體中文': 'zh-tw',
    'Русский': 'ru',
    '日本語': 'ja-jp',
    'Polski': 'pl',
    'Português (Brasil)': 'pt-br',
}


def numeric_version(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]+\.[0-9]+(?:\.[0-9]+){0,2}', value):
        raise ValueError('Mod Settings 版本必须包含 2 到 4 个数值段。')
    parts = tuple(map(int, value.split('.')))
    if any(part > 2147483647 for part in parts):
        raise ValueError('Mod Settings 版本数值段不能超过 Int32。')
    return parts + (0,) * (4 - len(parts))


def read_changelogs(body, tag):
    if not isinstance(body, str):
        raise ValueError(f'{tag}: Mod Settings Release 缺少更新日志正文。')
    sections = re.split(r'(?m)^ {0,3}#[ \t]+([^\r\n]+)', body)
    changelogs = {}
    for heading, content in zip(sections[1::2], sections[2::2]):
        language = LANGUAGE_HEADINGS.get(heading.strip())
        content = content.strip()
        if language is None or not content:
            continue
        if language in changelogs:
            raise ValueError(f'{tag}: Mod Settings Release 重复声明语言 {language}。')
        changelogs[language] = content
    if not changelogs:
        raise ValueError(f'{tag}: Mod Settings Release 没有可读取的语言段落。')
    return changelogs


def asset_metadata(release, tag):
    name = f'{PACKAGE_PREFIX}{tag}.zip'
    matches = [asset for asset in release['assets'] if asset.get('name') == name]
    if len(matches) != 1 or matches[0].get('state') != 'uploaded':
        raise ValueError(f'{tag}: 应当只有一个已上传的 {name}。')
    asset = matches[0]
    expected_url = f'https://github.com/{REPOSITORY}/releases/download/{tag}/{name}'
    if asset.get('browser_download_url') != expected_url:
        raise ValueError(f'{tag}: API 附件 URL 与发布仓路径不一致。')
    size, digest = asset.get('size'), asset.get('digest')
    if type(size) is not int or not 0 < size <= MAX_PACKAGE_BYTES:
        raise ValueError(f'{tag}: API 附件大小无效或超过 25 MiB。')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest) or digest[7:] == '0' * 64:
        raise ValueError(f'{tag}: API 附件必须提供有效的 SHA256 摘要。')
    return expected_url, {'name': name, 'size': size, 'sha256': digest[7:].lower()}


def validate_zip_format(body, entries):
    # UpdatePackageExtractor reads ordinary single-volume ZIP offsets directly.
    end = body.rfind(b'PK\x05\x06', max(0, len(body) - 65557))
    if end < 0 or end + 22 > len(body):
        raise ValueError('ZIP 结束目录损坏。')
    disk, directory_disk, disk_count, count, directory_size, offset, comment = struct.unpack_from('<4H2IH', body, end + 4)
    if (disk or directory_disk or disk_count != count or count != len(entries) or count == 65535
        or offset + directory_size != end or end + 22 + comment != len(body)):
        raise ValueError('不支持多卷、Zip64 或目录偏移无效的 ZIP。')
    for entry in entries:
        central = struct.unpack_from('<4s6H3I5H2I', body, offset)
        if (central[0] != b'PK\x01\x02' or central[13] or 0xFFFFFFFF in (central[8], central[9], central[16])
            or central[16] != entry.header_offset):
            raise ValueError('不支持多卷、Zip64 或条目偏移无效的 ZIP。')
        offset += 46 + sum(central[10:13])
        signature, _, flags, compression = struct.unpack_from('<4s3H', body, entry.header_offset)
        if (signature != b'PK\x03\x04' or (flags | entry.flag_bits) & 1
            or compression != entry.compress_type or compression not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise ValueError('ZIP 条目加密、压缩方式不受支持或本地文件头不一致。')
    if offset != end:
        raise ValueError('ZIP 中央目录大小不匹配。')


def package_paths(entries):
    # Require portable, unambiguous paths: the client also runs on case-sensitive filesystems.
    paths, seen, tree = [], set(), {}
    for entry in entries:
        path = entry.orig_filename.replace('\\', '/')
        parts = path.rstrip('/').split('/')
        if (path.startswith('/') or any(not part or part in ('.', '..') or part.endswith((' ', '.'))
            or re.search(r'[\x00-\x1f\x7f:<>"|?*]', part)
            or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part, re.IGNORECASE) for part in parts)
            or (not entry.flag_bits & 0x800 and not path.isascii())):
            raise ValueError('ZIP 包含非法、不安全或非 UTF-8 的条目路径。')
        path = '/'.join(parts)
        if path.casefold() in seen:
            raise ValueError('ZIP 包含重复或大小写冲突的条目。')
        seen.add(path.casefold())
        directory = entry.orig_filename.replace('\\', '/').endswith('/')
        for index in range(1, len(parts) + 1):
            current = '/'.join(parts[:index])
            node = (current, directory or index < len(parts))
            if current.casefold() in tree and tree[current.casefold()] != node:
                raise ValueError('ZIP 条目存在文件/目录或大小写冲突。')
            tree[current.casefold()] = node
        if not directory:
            paths.append((path, entry))
    return paths


def plugin_dll(body):
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as package:
            entries = package.infolist()
            validate_zip_format(body, entries)
            files = package_paths(entries)
            matches = [(path, entry) for path, entry in files if path.split('/')[-1].casefold() == 'oc2modsettings.dll']
            if len(matches) != 1:
                raise ValueError('ZIP 必须恰好包含一个 OC2ModSettings.dll。')
            path, entry = matches[0]
            source = path[:-len('OC2ModSettings.dll')]
            if (not path.endswith('OC2ModSettings.dll') or source not in
                ('', 'BepInEx/plugins/OC2ModSettings/', 'BepInEx/plugins/', 'OC2ModSettings/')):
                raise ValueError('ZIP 插件目录布局或文件名大小写不受客户端支持。')
            if any(not name.startswith(source) or (name != path and name.lower().endswith('.dll')) for name, _ in files):
                raise ValueError('ZIP 包含插件目录外文件或额外 DLL。')
            if not 0 < entry.file_size <= MAX_DLL_BYTES:
                raise ValueError('Mod Settings DLL 大小无效。')
            # Validate local names/headers of sidecars as well; no files are extracted.
            for _, other in files:
                with package.open(other):
                    pass
            with package.open(entry) as stream:
                dll = stream.read(MAX_DLL_BYTES + 1)
            if len(dll) != entry.file_size:
                raise ValueError('Mod Settings DLL 大小不匹配。')
            return dll
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, struct.error, UnicodeError) as error:
        raise ValueError('Mod Settings ZIP 文件结构无效。') from error


def plugin_version(dll, reader):
    with tempfile.TemporaryDirectory(prefix='modsettingsmanager-metadata-') as folder:
        path = Path(folder) / 'OC2ModSettings.dll'
        path.write_bytes(dll)
        result = subprocess.run(['dotnet', str(reader), str(path)], capture_output=True,
                                text=True, encoding='utf-8', timeout=60)
    if result.returncode != 0:
        raise ValueError('DLL BepInPlugin 元数据检查失败。')
    try:
        version = json.loads(result.stdout)['version']
    except (ValueError, KeyError, TypeError):
        raise ValueError('插件版本读取器返回的元数据无效。') from None
    numeric_version(version)
    return version


def collect_release(release, reader):
    tag = release.get('tag_name')
    if not isinstance(tag, str) or not tag.startswith('v'):
        raise ValueError('Mod Settings Release Tag 必须为小写 v 加 2 到 4 个数值段。')
    tag_version = numeric_version(tag[1:])
    changelogs = read_changelogs(release.get('body'), tag)
    url, asset = asset_metadata(release, tag)
    body = download(url, asset['size'])
    if hashlib.sha256(body).hexdigest() != asset['sha256']:
        raise ValueError(f'{tag}: 下载的 ZIP 与 API 提供的 SHA256 不一致。')
    version = plugin_version(plugin_dll(body), reader)
    if tag_version != numeric_version(version):
        raise ValueError(f'{tag}: Release Tag 与 DLL BepInPlugin 版本不一致。')
    return {
        'tag': tag,
        'version': version,
        'publishedAt': release['published_at'],
        'changelogs': changelogs,
        'assets': [asset],
    }


def collect_releases(api, reader):
    releases = []
    page = 1
    while True:
        entries = api.request('GET', f'repos/{REPOSITORY}/releases?per_page=100&page={page}')
        releases.extend(release for release in entries if release.get('draft') is False
                        and release.get('prerelease') is False)
        if len(entries) < 100:
            break
        page += 1
    if not releases:
        raise ValueError(f'{REPOSITORY} 没有已公开的正式 Release。')
    releases.sort(key=lambda release: publication_time(release.get('published_at')), reverse=True)
    return [collect_release(release, reader) for release in releases[:RELEASE_LIMIT]]
