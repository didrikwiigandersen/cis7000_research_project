#!/usr/bin/env bash
# Optional private user-space CUDA libraries for Betty's older B200 drivers.
# No system changes. Verify the signed repository metadata, then the package.
set -euo pipefail
umask 077
cache=${SWEEP:-$HOME/sweep}/cache
mkdir -p "$cache"
dest="$cache/cuda-compat-13-1"
if [[ -f "$dest/usr/local/cuda-13.1/compat/libcuda.so.1" ]]; then exit 0; fi
[[ ! -e "$dest" ]]
tmp=$(mktemp -d "$cache/compat.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
base=https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64
fetch() { curl -fsSL --proto '=https' --retry 2 --max-time 180 "$base/$1" -o "$1"; }
fetch InRelease
gpgv --keyring /usr/share/keyrings/cm-cuda-archive-keyring.gpg InRelease
fetch Packages.gz
sum=$(awk 'length($1)==64 && $3=="Packages.gz" {print $1}' InRelease)
[[ $sum =~ ^[[:xdigit:]]{64}$ ]]
printf '%s  Packages.gz\n' "$sum" | sha256sum -c -
pkg=cuda-compat-13-1_590.48.01-0ubuntu1_amd64.deb
sum=5d63a1fd4806c60b82d3f93bdcb6eb8e2b56b4ee4900c1ce5a98e8312d5bcf98
gzip -dc Packages.gz | awk -v name="./$pkg" -v sha="$sum" '
    /^Filename:/ {file=$2}
    /^SHA256:/ && $2==sha && file==name {ok=1}
    END {exit !ok}'
fetch "$pkg"
printf '%s  %s\n' "$sum" "$pkg" | sha256sum -c -
dpkg-deb -x "$pkg" libs
test -f libs/usr/local/cuda-13.1/compat/libcuda.so.1
mv -T libs "$dest"
echo "Verified compatibility package staged in $dest"
