#!/usr/bin/env bash
# Create a private, unprivileged offline cache for the Rocky Linux 8.10 x86_64 adapter.
# Only public downloads and unpacking. No upstream checkout, prepare script, or installer runs.
set -euo pipefail
umask 077
test "$#" -eq 1 || { echo "usage: bash bench_prepare.sh NEW_CACHE" >&2; exit 2; }
mkdir -- "$1"
cd -- "$1"
mkdir -p tools/bin cache
fetch() {
  local file="$1" sha="$2" url="$3"
  curl --proto '=https' --proto-redir '=https' --retry 3 --max-time 300 --fail --silent --show-error --location "$url" --output "$file"
  printf '%s  %s\n' "$sha" "$file" | sha256sum --check --strict
}

fetch hwe.jsonl 89864f576c38eace67bf2f4b4279558621e12559b9fefc908ba8fc4be0164bf1 \
  https://huggingface.co/datasets/henryen/hwe-bench/resolve/ef3f000af6abdb4a8b4ba6292069694f4d17f14d/hwe_bench_full.jsonl
fetch v.whl 10b031668dd82c879c1bed9848d8e46ef836b7410a091faec0692edb7461d693 \
  https://files.pythonhosted.org/packages/4f/46/b5b817e9652f8179cef831b37a150866e9cbbb5bcad3d5d6fe86281bd3fd/verilator-5.54.0-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
fetch ccache.tar.xz 7766991b91b3a5a177ab33fa043fe09e72c68586d5a86d20a563a05b74f119c0 \
  https://github.com/ccache/ccache/releases/download/v4.11.3/ccache-4.11.3-linux-x86_64.tar.xz
unzip -q v.whl 'verilator/*' -d tools
tar -xf ccache.tar.xz --strip-components=1 -C tools/bin ccache-4.11.3-linux-x86_64/ccache
ln -s /usr/bin/python3 tools/bin/python
rpm_base=https://dl.rockylinux.org/pub/rocky/8/AppStream/x86_64/os/Packages/g
unpack() {
  local file="gcc-toolset-14-$1-14.2.1-11.el8_10.x86_64.rpm"
  fetch "$file" "$2" "$rpm_base/${file//+/%2B}"
  rpm -K "$file"
  rpm2cpio "$file" | (cd tools && cpio -idm --no-absolute-filenames --quiet)
}
unpack gcc f0e96cad0302503088b5d7731a44c1921539e4abea64eb4a7760c1f0871f3625
unpack gcc-c++ 7554b0e8511498aeb130f3e1e4efa2103b173a7fec2b7c928046e0ef06cffc36
unpack libstdc++-devel 18f42df5bb962d2f0d98ef3eaebb859270ca2eece65d0dc35b3c47bf2056e573
export GIT_TERMINAL_PROMPT=0
for repo in lowRISC/ibex openhwgroup/cva6 chipsalliance/caliptra-rtl; do
  git -c credential.helper= clone --bare --single-branch --no-tags "https://github.com/$repo.git" "${repo#*/}.git"
done
# The current default branch does not contain all archived PR bases.
git -C caliptra-rtl.git -c credential.helper= fetch --no-tags origin \
  b543f8a8e03313aaf92b28b115f8f7a0505633cb afcace4260759e8e0d3c39992ed8938c84cbefdb \
  d1a3be59fdadce8169398fd77acc717dc33d282c
