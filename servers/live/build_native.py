"""Build the two Live ASR libraries from verified, fixed inputs on a GB10."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tarfile


def unpack(archive: Path, target: Path) -> Path:
    """Only verified source/toolchain archives reach here. Drop the top directory."""
    target.mkdir(mode=0o700)
    with tarfile.open(archive, "r:*") as handle:
        handle.extractall(target, filter="data")
    (root,) = target.iterdir()
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Unexpected archive layout")
    return root


def compile_native(
    inputs: Path, stage: Path, output: Path, *, gpu=True, progress=print
):
    """No root access, system packages, background services or downloads."""
    stage = stage.resolve()
    inputs = inputs.resolve()
    output = output.resolve()
    stage.mkdir(mode=0o700, parents=True, exist_ok=True)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = {
        "HOME": str(stage),
        "LANG": "C.UTF-8",
        "PATH": "/usr/local/cuda/bin:/usr/bin:/bin",
        "TMPDIR": str(stage),
        "CMAKE_BUILD_PARALLEL_LEVEL": "2",
    }

    def run(*cmd):
        subprocess.run(cmd, check=True, env=env, stdin=subprocess.DEVNULL, cwd=stage)

    progress("Compiling the streaming recognizer")
    rust_root = unpack(inputs / "rustc.tar.xz", stage / "compiler") / "rustc"
    std = (
        unpack(inputs / "rust-std.tar.xz", stage / "stdlib")
        / "rust-std-aarch64-unknown-linux-gnu"
    )
    shutil.copytree(std / "lib", rust_root / "lib", dirs_exist_ok=True)
    run(
        rust_root / "bin/rustc",
        "--sysroot",
        rust_root,
        "--edition=2024",
        "--crate-name",
        "tinyasr",
        "--crate-type=cdylib",
        "--cfg",
        'feature="std"',
        "--cfg",
        'feature="c-api"',
        "-C",
        "opt-level=3",
        "-C",
        "panic=abort",
        "-C",
        "lto=thin",
        inputs / "tinyasr/src/lib.rs",
        "-o",
        output / "tiny.so",
    )

    progress("Compiling Qwen3 ASR with CUDA" if gpu else "Compiling Qwen3 ASR for CPU")
    source = unpack(inputs / "llama.tar.gz", stage / "sources")
    build = stage / "build"
    run(
        "cmake",
        "-S",
        source,
        "-B",
        build,
        "-G",
        "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        "-DBUILD_SHARED_LIBS=ON",
        "-DGGML_NATIVE=ON",
        "-DGGML_CCACHE=OFF",
        "-DLLAMA_BUILD_COMMON=OFF",
        "-DLLAMA_BUILD_TOOLS=OFF",
        "-DLLAMA_BUILD_TESTS=OFF",
        "-DLLAMA_BUILD_EXAMPLES=OFF",
        "-DLLAMA_BUILD_MTMD=ON",
        "-DLLAMA_BUILD_SERVER=OFF",
        "-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON",
        *(
            ["-DGGML_CUDA=ON", "-DCMAKE_CUDA_ARCHITECTURES=121"]
            if gpu
            else ["-DGGML_CUDA=OFF"]
        ),
    )
    run("cmake", "--build", build, "--target", "mtmd", "llama", "--parallel", "2")
    for lib in sorted((build / "bin").glob("lib*.so*")):
        if lib.is_symlink():
            link = os.readlink(lib)
            if Path(link).name != link:
                raise ValueError("Unexpected library path")
            (output / lib.name).symlink_to(link)
        elif lib.is_file():
            shutil.copyfile(lib, output / lib.name)
    cpp = Path(__file__).resolve().with_name("asr.cpp")
    run(
        "g++",
        "-std=c++17",
        "-O3",
        "-fPIC",
        "-shared",
        cpp,
        "-I",
        source / "include",
        "-I",
        source / "ggml/include",
        "-I",
        source / "tools/mtmd",
        "-L",
        output,
        "-Wl,-rpath,$ORIGIN",
        "-lmtmd",
        "-lllama",
        "-o",
        output / "verify.so",
    )
