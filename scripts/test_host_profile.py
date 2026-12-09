#!/usr/bin/env python3
"""Verify that the relocated host toolchain can generate and consume an IR profile."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def validate(root):
    clang = root / "bin/clang"
    profdata = root / "bin/llvm-profdata"
    resource = Path(subprocess.check_output([clang, "-print-resource-dir"], text=True).strip())
    if root not in resource.resolve().parents or not any(
        (resource / "lib").glob("*/libclang_rt.profile*.a")
    ):
        raise ValueError(f"missing packaged profile runtime under {resource}")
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
        subprocess.run([clang, "-O2", "-fprofile-generate", source, "-o", train], check=True)
        subprocess.run([train], env=dict(os.environ, LLVM_PROFILE_FILE=str(raw)), check=True)
        subprocess.run([profdata, "merge", raw, "-o", indexed], check=True)
        counts = subprocess.check_output(
            [profdata, "show", "--function=visit", "--counts", indexed], text=True)
        if "Block counts: [4]" not in counts:
            raise ValueError(f"unexpected training counts for visit:\n{counts}")
        subprocess.run([clang, "-O2", "-Werror=profile-instr-out-of-date",
                        "-Werror=profile-instr-unprofiled", f"-fprofile-use={indexed}",
                        source, "-o", release], check=True)
        output = work / "release.profraw"
        subprocess.run([release], env=dict(os.environ, LLVM_PROFILE_FILE=str(output)), check=True)
        if output.exists():
            raise ValueError("the profile-use executable emitted instrumentation records")


if __name__ == "__main__":
    validate(Path(sys.argv[1]).resolve())
