#!/usr/bin/env python3
"""Verify that the relocated host toolchain can generate and consume an IR profile."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile


PROFILE_RUNTIME = {
    "aarch64-apple-darwin": "darwin/libclang_rt.profile_osx.a",
    "x86_64-linux-gnu": "linux/libclang_rt.profile-x86_64.a",
}


def run(args, *, capture=False, env=None):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE if capture else None,
                          env=env, timeout=120).stdout


def check_runtime(root, resource, target):
    resource = resource.resolve()
    if root not in resource.parents:
        raise ValueError(f"Clang resource directory {resource} is outside payload {root}")
    lib = resource / "lib"
    expected = PROFILE_RUNTIME[target]
    archives = sorted(p.relative_to(lib).as_posix() for p in lib.rglob("libclang_rt.profile*.a"))
    if archives != [expected] or not (lib / expected).is_file():
        raise ValueError(f"expected only {expected} under {lib}, found {archives}")
    if root not in (lib / expected).resolve().parents:
        raise ValueError(f"host profile library {lib / expected} resolves outside payload {root}")


def validate(root, target):
    clang = root / "bin/clang"
    profdata = root / "bin/llvm-profdata"
    nm = root / "bin/llvm-nm"
    resource = Path(run([clang, "-print-resource-dir"], capture=True).strip())
    check_runtime(root, resource, target)
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        source = work / "profile.c"
        source.write_text("""\
static volatile unsigned calls;
__attribute__((noinline)) void visit(void) { ++calls; }
int main(void) {
    for (unsigned i = 0; i < 4; ++i) visit();
    return calls != 4;
}
""")
        train, release = work / "train", work / "release"
        raw, indexed = work / "train.profraw", work / "train.profdata"
        run([clang, "-O2", "-fprofile-generate", source, "-o", train])
        run([train], env=dict(os.environ, LLVM_PROFILE_FILE=str(raw)))
        run([profdata, "merge", raw, "-o", indexed])
        counts = run([profdata, "show", "--function=visit", "--counts", indexed], capture=True)
        if not re.search(r"^\s*Block counts:\s*\[\s*4\s*\]\s*$", counts, re.M):
            raise ValueError(f"unexpected training counts for visit:\n{counts}")
        run([clang, "-O2", "-Werror=profile-instr-out-of-date", "-Werror=profile-instr-unprofiled",
             f"-fprofile-use={indexed}", source, "-o", release])
        run([release])
        for binary, instrumented in ((train, True), (release, False)):
            symbols = run([nm, "--defined-only", "--just-symbol-name", binary], capture=True)
            has_profile_runtime = any(s.lstrip("_").startswith("llvm_profile_")
                                      for s in symbols.splitlines())
            if has_profile_runtime != instrumented:
                raise ValueError(f"unexpected profile runtime symbols in {binary.name}: "
                                 f"expected instrumented={instrumented}")

    print(f"Verified host profile runtime, training counts and profile-use executable for {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="relocated toolchain directory")
    parser.add_argument("target", choices=PROFILE_RUNTIME)
    args = parser.parse_args()
    validate(args.root.resolve(), args.target)
