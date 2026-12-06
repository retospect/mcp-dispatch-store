"""The installed interface needs no third-party imports, including pytest."""

import subprocess
import sys
from pathlib import Path


def test_the_package_and_contract_import_with_only_the_standard_library(
    tmp_path: Path,
) -> None:
    source = Path(__file__).resolve().parents[1] / "src"
    script = f"""
import sys
from pathlib import Path
import sysconfig

source = Path({str(source)!r}).resolve()
sys.path.insert(0, str(source))
import mcp_dispatch_store as api
from mcp_dispatch_store.testing import check_store

check_store(api.MemoryStore, api)
assert 'pytest' not in sys.modules
standard = Path(sysconfig.get_path('stdlib')).resolve()
allowed_names = sys.stdlib_module_names | {{'__main__', 'mcp_dispatch_store'}}
for name, module in tuple(sys.modules.items()):
    assert name.split('.')[0] in allowed_names or name.startswith('_sysconfigdata_'), name
    location = getattr(module, '__file__', None)
    if location is None:
        continue
    path = Path(location).resolve()
    assert path.is_relative_to(standard) or path.is_relative_to(source), (name, path)
    assert 'site-packages' not in path.parts, (name, path)
print('standard library only')
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "standard library only"
