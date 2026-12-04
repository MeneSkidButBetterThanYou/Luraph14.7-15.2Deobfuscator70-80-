"""Small adapter for the Zstandard API used by the local Luraph v14 engine.

The packaged desktop build ships Python 3.14's native compression.zstd module,
so no downloaded Python dependency or network lookup is needed. On older
Pythons (3.13 and below) the adapter falls back to the `zstd` command-line tool
(DEOB_ZSTD_EXE overrides its path) so v14 inputs no longer crash at import.
"""
import io
import os
import shutil
import subprocess

try:
    from compression import zstd as _zstd
except ImportError:  # Python < 3.14
    _zstd = None


if _zstd is not None:
    ZstdError = _zstd.ZstdError

    class ZstdDecompressor:
        def stream_reader(self, source):
            return _zstd.open(source, mode="rb")
else:
    class ZstdError(Exception):
        pass

    def _exe():
        exe = os.environ.get("DEOB_ZSTD_EXE") or shutil.which("zstd")
        if not exe:
            raise ZstdError("no Zstandard decoder: use Python 3.14+ or install the zstd tool")
        return exe

    class ZstdDecompressor:
        def stream_reader(self, source):
            data = source.read()
            res = subprocess.run([_exe(), "-d", "-c", "-q"], input=data, capture_output=True)
            if res.returncode != 0:
                raise ZstdError(res.stderr.decode("utf-8", "replace").strip() or "zstd failed")
            return io.BytesIO(res.stdout)
