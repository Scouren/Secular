"""PEP 517 backend for rla: `zig build py`, then zip python/rla/ as rla/.

Adapted from SpiceRack's tools/wheel_backend.py. Zig 0.18.0-dev.1151 must be on PATH.
The extension uses only CPython's limited API (3.10), so one wheel, tagged
cp310-abi3-<platform>, serves Python 3.10 and later. It links nothing but
libc, so the tag is the build target, not the build host:

- Linux: glibc 2.28, tagged manylinux_2_28_<arch>, without auditwheel.
- macOS: $MACOSX_DEPLOYMENT_TARGET, default 11.0, tagged macosx_<major>_<minor>_<arch>.
- Anything else: the interpreter's own platform and Zig's native target.

The wheel holds python/rla/*.py and the extension. The version is build.zig.zon's.
It declares no dependency on LayoutRack, which `rla.sky130` imports for SKY130's layers
and rules: LayoutRack is not on PyPI yet. `import rla` works without it; importing
`rla.sky130` without it raises an ImportError that says how to get it.
"""
import base64, hashlib, io, os, platform, re, subprocess, sys, sysconfig, tarfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "python", "rla")
# What `zig build py` needs, plus what the wheel ships.
SDIST = ["build.zig", "build.zig.zon", "src", "lint", "python",
         "scripts/wheel_backend.py", "pyproject.toml", "LICENSE", "README.md"]
GLIBC = "2.28"


def _version():
    with open(os.path.join(ROOT, "build.zig.zon")) as f:
        return re.search(r'\.version\s*=\s*"([^"]+)"', f.read()).group(1)


def _metadata():
    readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    return (
        "Metadata-Version: 2.4\n"
        "Name: rla\n"
        f"Version: {_version()}\n"
        "Summary: Analog IC layout as relationships, not coordinates: Substrate 2's layout model on a Zig core\n"
        "Project-URL: Homepage, https://github.com/Scouren/Secular\n"
        "Project-URL: Issues, https://github.com/Scouren/Secular/issues\n"
        "License-Expression: BSD-3-Clause\n"
        "License-File: LICENSE\n"
        "Requires-Python: >=3.10\n"
        "Description-Content-Type: text/markdown\n"
        "\n" + readme
    )


def _target():
    """(Zig -Dtarget or None for native, wheel platform tag) for this interpreter."""
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
    if sys.platform == "linux" and arch in ("x86_64", "aarch64"):
        return f"{arch}-linux-gnu.{GLIBC}", f"manylinux_{GLIBC.replace('.', '_')}_{arch}"
    if sys.platform == "darwin" and arch in ("x86_64", "aarch64"):
        major, minor = (os.environ.get("MACOSX_DEPLOYMENT_TARGET", "11.0").split(".") + ["0"])[:2]
        return f"{arch}-macos.{major}.{minor}", f"macosx_{major}_{minor}_{'arm64' if arch == 'aarch64' else arch}"
    return None, sysconfig.get_platform().replace("-", "_").replace(".", "_")


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    target, plat = _target()
    cmd = ["zig", "build", "py", "-Doptimize=ReleaseSafe"] + ([f"-Dtarget={target}"] if target else [])
    subprocess.run(cmd, cwd=ROOT, check=True)
    tag = f"cp310-abi3-{plat}"
    dist = f"rla-{_version()}.dist-info"
    files = {}
    for n in sorted(os.listdir(PKG)):
        if n.endswith(".py") or n == "_core.abi3.so":
            with open(os.path.join(PKG, n), "rb") as f:
                files[f"rla/{n}"] = f.read()
    files[f"{dist}/METADATA"] = _metadata().encode()
    with open(os.path.join(ROOT, "LICENSE"), "rb") as f:
        files[f"{dist}/licenses/LICENSE"] = f.read()
    files[f"{dist}/WHEEL"] = f"Wheel-Version: 1.0\nGenerator: rla\nRoot-Is-Purelib: false\nTag: {tag}\n".encode()
    record = io.StringIO()
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.write(f"{name},sha256={digest},{len(data)}\n")
    record.write(f"{dist}/RECORD,,\n")
    files[f"{dist}/RECORD"] = record.getvalue().encode()
    name = f"rla-{_version()}-{tag}.whl"
    with zipfile.ZipFile(os.path.join(wheel_directory, name), "w", zipfile.ZIP_DEFLATED) as z:
        for arc, data in files.items():
            z.writestr(arc, data)
    return name


def build_sdist(sdist_directory, config_settings=None):
    base = f"rla-{_version()}"

    def keep(info):
        # No build output: caches, bytecode, the extension `zig build py` leaves in python/rla/.
        if "__pycache__" in info.name.split("/") or info.name.endswith((".so", ".pyc")):
            return None
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info

    name = f"{base}.tar.gz"
    with tarfile.open(os.path.join(sdist_directory, name), "w:gz", format=tarfile.PAX_FORMAT) as t:
        for p in SDIST:
            t.add(os.path.join(ROOT, p), f"{base}/{p}", filter=keep)
        pkg_info = _metadata().encode()
        info = tarfile.TarInfo(f"{base}/PKG-INFO")
        info.size = len(pkg_info)
        t.addfile(info, io.BytesIO(pkg_info))
    return name
