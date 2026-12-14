"""Persistent local ClipIntel settings, independent of research data."""
import json
import os
import tempfile
from pathlib import Path
from threading import RLock

class SettingsEngine:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path(__file__).resolve().parent / 'settings.json'
        self.lock = RLock()

    def get(self):
        with self.lock:
            data = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            return {'export_folder': data.get('export_folder') or str(Path.home() / 'Videos' / 'ClipIntel')}

    def set_export_folder(self, value):
        with self.lock:
            value = (value or '').strip()
            if value:
                folder = Path(value).expanduser()
                if not folder.is_absolute():
                    raise ValueError('Enter an absolute folder path.')
                if folder.exists() and not folder.is_dir():
                    raise ValueError('Path is not a folder.')
                value = str(folder.resolve())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(dir=self.path.parent, prefix='.settings-', suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump({'export_folder': value or None}, f, indent=2)
                os.replace(temp, self.path)
            finally:
                Path(temp).unlink(missing_ok=True)
            return self.get()

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test', action='store_true', required=True)
    parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        engine = SettingsEngine(root / 'settings.json')
        default = str(Path.home() / 'Videos' / 'ClipIntel')
        assert engine.get()['export_folder'] == default
        print('PASS: Default folder')
        custom = str(root / 'clips')
        assert engine.set_export_folder(custom)['export_folder'] == custom
        print('PASS: Custom folder')
        assert SettingsEngine(engine.path).get()['export_folder'] == custom
        print('PASS: Persistence')
        try:
            engine.set_export_folder('relative/path')
        except ValueError:
            pass
        else:
            raise AssertionError('Relative path accepted')
        assert engine.get()['export_folder'] == custom
        print('PASS: Invalid path rejected without changing settings')
        assert engine.set_export_folder(None)['export_folder'] == default
        print('PASS: Restore default')
        assert not Path(custom).exists()
        print('PASS: No export folders or research files modified')
    print('All 6 checks passed.')
