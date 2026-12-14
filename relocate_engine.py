"""Move recorded exports without overwriting existing files."""
import os
import shutil
from pathlib import Path


def relocate(history, export_id, destination):
    folder = Path(destination).expanduser()
    if not folder.is_absolute():
        raise ValueError('Destination must be an absolute folder path.')
    folder = folder.resolve()
    with history.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM export_history WHERE id=?', (export_id,)).fetchone()
        if row is None:
            raise KeyError('Export not found')
        source = Path(row['path'])
        if not source.is_file():
            raise FileNotFoundError('Export file is missing')
        target = folder / source.name
        if target.resolve() == source.resolve():
            return history.decode(row)
        folder.mkdir(parents=True, exist_ok=True)
        # Exclusive creation protects existing files, including concurrent exports.
        with source.open('rb') as inp:
            out = target.open('xb')
            try:
                with out:
                    shutil.copyfileobj(inp, out)
                    out.flush()
                    os.fsync(out.fileno())
                if target.stat().st_size != source.stat().st_size:
                    raise OSError('Copied file size does not match source')
                db.execute('UPDATE export_history SET path=?, size_bytes=? WHERE path=?',
                           (str(target), target.stat().st_size, str(source)))
                db.commit()
            except Exception:
                target.unlink(missing_ok=True)
                raise
        warning = None
        try:
            source.unlink()
        except OSError:
            warning = 'Destination saved; original could not be removed. Both copies remain.'
        result = history.decode(db.execute('SELECT * FROM export_history WHERE id=?',(export_id,)).fetchone())
        result['relocation_warning'] = warning
        return result

if __name__ == '__main__':
    import tempfile
    from export_history import ExportHistory
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); h = ExportHistory(root/'test.db')
        source = root/'clip.mp4'; source.write_bytes(b'clip data')
        item = h.record('test',dict(id=1,video_url='test',title='clip',start=0,end=1),'1080',dict(path=str(source),duration=1,size_bytes=9,elapsed_seconds=1))
        i=item['id']; dest=root/'new'; dest.mkdir(); (dest/source.name).write_bytes(b'existing')
        try: relocate(h,i,dest)
        except FileExistsError: pass
        else: raise AssertionError('Overwrite allowed')
        assert source.exists() and (dest/source.name).read_bytes()==b'existing' and h.get(i)['path']==str(source)
        print('PASS: Collision preserves both files and history')
        (dest/source.name).unlink(); result=relocate(h,i,dest)
        assert not source.exists() and Path(result['path']).read_bytes()==b'clip data'
        print('PASS: Move preserves file contents')
        assert h.get(i)['path']==str(dest/source.name) and h.get(i)['file_available']
        print('PASS: Persistent path update')
        assert relocate(h,i,dest)['path']==result['path']; print('PASS: Same folder is safe')
        try: relocate(h,i,'relative')
        except ValueError: pass
        else: raise AssertionError('Relative path accepted')
        print('PASS: Relative destination rejected')
        (dest/source.name).unlink()
        try: relocate(h,i,root/'other')
        except FileNotFoundError: pass
        else: raise AssertionError('Missing source accepted')
        print('PASS: Missing source rejected')
    print('All 6 checks passed.')
