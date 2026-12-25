"""Portable data and one-time import from pre-portable versions of CodeGuard."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile


def portable_root():
    # A one-file executable extracts __file__ into a temporary directory.
    program = sys.executable if getattr(sys, 'frozen', False) else __file__
    return Path(program).resolve().parent / 'data'


DATA = portable_root()
LEGACY = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'CodeGuard'
FOLDERS = ('reports', 'mirrors', 'exports')
PENDING = '.pending-import.json'


def _check_path(path):
    if path.is_symlink() or (getattr(path.lstat(), 'st_file_attributes', 0)
                             & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError(f'数据目录包含链接，无法安全迁移。请检查 {path}')


def _inventory(root):
    """Hash only CodeGuard data, never unrelated files beside a legacy installation."""
    result = {}
    def visit(path):
        _check_path(path)
        if path.is_dir():
            for child in path.iterdir():
                visit(child)
        else:
            if path.name.endswith(('.tmp', '.lock')):
                raise OSError(f'旧版数据可能正在写入，请退出旧版后重试。文件 {path}')
            with path.open('rb') as source:
                result[path.relative_to(root).as_posix()] = hashlib.file_digest(source, 'sha256').hexdigest()

    for name in ('config.json', *FOLDERS):
        path = root / name
        if path.exists() or path.is_symlink():
            visit(path)
    return result


def _copy_verified(source, dest, before):
    for name in FOLDERS:
        folder = source / name
        if folder.is_dir():
            shutil.copytree(folder, dest / name, symlinks=True)
        else:
            (dest / name).mkdir()
    if 'config.json' in before:
        shutil.copy2(source / 'config.json', dest / 'config.json')
    if _inventory(dest) != before or _inventory(source) != before:
        raise OSError('复制期间旧版数据发生变化或校验失败，请关闭旧版后重试。')


def _finish_import(data, previous, staged, current):
    """Catch up a copy made while the old process was still polling."""
    local = _inventory(data)
    # Install Git objects and reports before refs and the reviewed revision.
    def priority(name):
        if name.endswith('/state.json') or name == 'config.json':
            return 2
        return 1 if '/refs/' in name else 0

    for name in sorted(current, key=priority):
        # Preserve local edits and allow interrupted catch-up to resume file by file.
        if local.get(name) == previous.get(name) and previous.get(name) != current[name]:
            target = data / name
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged / name, target)


def prepare_data(data=DATA, legacy=LEGACY, *, preload=False):
    """Run after acquiring the single-instance lock, before loading configuration.

    preload is for taking a verified snapshot ahead of an upgrade while the legacy
    version is still open. The next normal startup reconciles it once.
    """
    receipt_path = data / PENDING
    if data.exists():
        _check_path(data)
    needs_import = not data.exists() or not any(data.iterdir())
    if needs_import or receipt_path.is_file():
        # Bind a pending import to this machine's paths. Moving a portable copy
        # must never import another user's settings into it.
        origin = hashlib.sha256(os.fsencode(str(legacy.resolve()) + '\0' + str(data.resolve()))).hexdigest()
        previous = {}
        same_origin = True
        if not needs_import:
            _check_path(receipt_path)
            receipt = json.loads(receipt_path.read_text(encoding='utf8'))
            if not isinstance(receipt, dict) or not isinstance(receipt.get('files'), dict):
                raise ValueError('迁移记录格式异常，请检查 ' + str(receipt_path))
            previous = receipt['files']
            same_origin = receipt.get('origin') == origin
        if same_origin and legacy.is_dir() and data.resolve() != legacy.resolve():
            before = _inventory(legacy)
            if before and before != previous:
                with tempfile.TemporaryDirectory(dir=data.parent, prefix='.codeguard-import-') as tmp:
                    staged = Path(tmp) / 'snapshot'
                    staged.mkdir()
                    _copy_verified(legacy, staged, before)
                    if needs_import:
                        if preload:
                            (staged / PENDING).write_text(json.dumps(dict(origin=origin, files=before)), encoding='utf8')
                        if data.exists():
                            data.rmdir()  # Only succeeds if the target is still empty.
                        staged.rename(data)
                    else:
                        _finish_import(data, previous, staged, before)
        if not preload:
            receipt_path.unlink(missing_ok=True)

    data.mkdir(exist_ok=True)
    for name in FOLDERS:
        folder = data / name
        folder.mkdir(exist_ok=True)
        _check_path(folder)
    # Fail visibly on a read-only installation instead of switching back to C:.
    with tempfile.NamedTemporaryFile(dir=data):
        pass
