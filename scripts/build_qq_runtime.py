"""Build the Windows QQ runtime from the project's Napuketto sources."""

import argparse
from base64 import b64decode
import hashlib
import json
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parents[1] / "qq_worker"
NODE_VERSION = "24.16.0"
NODE_SHA256 = "edaca9bd58ec8e92037dac4e877d52f6b8f430b81c18b57e264b4e2fb111cd56"
NODE_ARCHIVE = f"node-v{NODE_VERSION}-win-x64"
LOADER_URL = "https://registry.npmjs.org/@napuketto/loader/-/loader-0.20.0.tgz"
LOADER_SHA512 = b64decode(
    "F/R6ZKmTlQUgJogvQcSDaTrQhxLlBB+/zdKOSCEuMOjya5nCVtNdUVfiQGFozPwfVPBirzqjFtWvPaxDkx1iLQ=="
)


def verify_node_zip(path):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != NODE_SHA256:
            raise ValueError("Node.js ZIP checksum mismatch")


def stage_qq_runtime(node_zip, runtime, tools):
    runtime.mkdir(parents=True)
    compiler = tools / "compiler"
    compiler.mkdir(parents=True)
    for directory in (runtime, compiler):
        for name in ("package.json", "package-lock.json"):
            shutil.copy2(SOURCE / name, directory / name)
    for name in ("worker.cjs", "host.cjs"):
        shutil.copy2(SOURCE / name, runtime / name)

    prefix = f"{NODE_ARCHIVE}/"
    with ZipFile(node_zip) as source:
        for item in source.infolist():
            if not item.filename.startswith(prefix) or item.is_dir():
                continue
            name = item.filename.removeprefix(prefix)
            if name == "node.exe":
                dest = runtime / name
            elif name == "LICENSE":
                dest = runtime / "LICENSE.node"
            elif name.startswith("node_modules/npm/"):
                dest = tools / name
            else:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with source.open(item) as data, dest.open("wb") as output:
                shutil.copyfileobj(data, output)

    npm = [
        str(runtime / "node.exe"),
        str(tools / "node_modules/npm/bin/npm-cli.js"),
        "ci", "--ignore-scripts", "--no-bin-links", "--no-audit", "--no-fund",
        "--registry=https://registry.npmjs.org", "--fetch-retries=1", "--fetch-timeout=60000",
    ]
    subprocess.run([*npm, "--include=dev"], cwd=compiler, check=True)
    subprocess.run([*npm, "--omit=dev"], cwd=runtime, check=True)
    prune_dev_files(runtime)

    source = SOURCE / "napuketto"
    output = runtime / "napuketto"
    output.mkdir()
    shutil.copy2(source / "LICENSE", output)
    shutil.copy2(source / "UPSTREAM.md", output)
    esbuild = compiler / "node_modules/@esbuild/win32-x64/esbuild.exe"
    for part in ("kernel", "loader"):
        subprocess.run(
            [
                str(esbuild), str(source / part / "entry.ts"),
                "--bundle", "--packages=external", "--platform=node", "--format=esm",
                "--target=node24", f"--outfile={output / part / 'index.mjs'}",
            ],
            cwd=SOURCE,
            check=True,
        )
    for name in ("package.json", "releases.json"):
        shutil.copy2(source / "loader" / name, output / "loader")
    stage_windows_assets(output / "loader")


def prune_dev_files(runtime):
    packages = json.loads((runtime / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name in packages:
        if not name.startswith("node_modules/"):
            continue
        package = runtime / name
        extras = (
            ".github", ".husky", "test", "tests", "types/tests", "benchmarks",
            "examples", "example.js", "docs", "fixtures", "test.js", "bench.js", "benchmark.js",
            "eslint.config.js", "tsconfig.json",
            "index.test-d.ts", "types/index.tst.ts", ".travis.yml", ".taprc",
            ".gitattributes", ".eslintignore", ".prettierignore", ".nojekyll",
            ".editorconfig", "inc-version.sh",
        )
        if name == "node_modules/zod":
            extras += ("src",)
        if name == "node_modules/@pinojs/redact":
            extras += ("scripts",)
        for extra in extras:
            path = package / extra
            if path.is_dir():
                shutil.rmtree(path)
            elif path.is_file():
                path.unlink()


def stage_windows_assets(loader):
    # The npm archive supplies only the Windows DLL, 7-Zip and their notices.
    with urlopen(LOADER_URL, timeout=60) as response:
        archive = response.read(8 * 1024 * 1024 + 1)
    if hashlib.sha512(archive).digest() != LOADER_SHA512:
        raise ValueError("Napuketto loader archive checksum mismatch")
    with tarfile.open(fileobj=BytesIO(archive), mode="r:gz") as source:
        for name in (
            "native/prebuilt/win32-x64/QQNT.dll",
            "native/prebuilt/win32-x64/NOTICE.md",
            "assets/7zip/7z.exe",
            "assets/7zip/7z.dll",
            "assets/7zip/License.txt",
        ):
            dest = loader / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(f"package/{name}") as data, dest.open("wb") as output:
                shutil.copyfileobj(data, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node-zip", type=Path, help="Use a local official Node.js ZIP")
    parser.add_argument("--output", type=Path, default=SOURCE.parent / "runtime/qq")
    args = parser.parse_args()
    runtime = args.output.resolve()
    runtime.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="qq-runtime-", dir=runtime.parent) as directory:
        staging = Path(directory)
        node_zip = args.node_zip
        if node_zip is None:
            node_zip = staging / f"{NODE_ARCHIVE}.zip"
            with urlopen(f"https://nodejs.org/dist/v{NODE_VERSION}/{node_zip.name}", timeout=90) as response:
                with node_zip.open("wb") as output:
                    shutil.copyfileobj(response, output)
        verify_node_zip(node_zip)
        staged = staging / "qq"
        stage_qq_runtime(node_zip, staged, staging / "tools")
        runtime.mkdir(exist_ok=True)
        # Existing runtime folders can contain local logs and user files.
        # Replace the generated dependencies as a whole so an upgrade from
        # the old build cannot keep unused Napuketto packages.
        modules = runtime / "node_modules"
        previous_modules = staging / "previous-node-modules"
        if modules.exists():
            modules.rename(previous_modules)
        try:
            (staged / modules.name).rename(modules)
        except OSError:
            if previous_modules.exists():
                previous_modules.rename(modules)
            raise
        for name in ("node.exe", "LICENSE.node", "worker.cjs", "host.cjs", "package.json", "package-lock.json"):
            shutil.copy2(staged / name, runtime / name)
        shutil.copytree(staged / "napuketto", runtime / "napuketto", dirs_exist_ok=True)
    print(runtime)


if __name__ == "__main__":
    main()
