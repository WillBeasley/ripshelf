#!/usr/bin/env bash
# Check whether a newer MakeMKV is out than the one the Dockerfile pins.
# The weekly makemkv-update-check workflow runs this; it works locally too.
#   scripts/check-makemkv-version.sh [body.md]
# Prints the pinned and latest versions. In Actions it also writes pinned,
# latest and update_due to $GITHUB_OUTPUT. When an update is due it downloads
# the new tarballs and writes an issue body with the Dockerfile lines to change
# to body.md (default: $RUNNER_TEMP or /tmp, makemkv-update.md).
# DOCKERFILE=path reads another Dockerfile (for testing). Needs curl and sha256sum.
# Fails when the download page has no version in it, so a change to the page's
# layout shows up as a failed run rather than a quiet "current".
set -euo pipefail

dockerfile=${DOCKERFILE:-$(dirname "$0")/../Dockerfile}
page=https://www.makemkv.com/download/
forum='https://forum.makemkv.com/forum/viewtopic.php?f=3&t=224'
body=${1:-${RUNNER_TEMP:-/tmp}/makemkv-update.md}

arg() {
  local value
  value=$(sed -n "s/^ARG $1=//p" "$dockerfile" | head -n 1)
  [ -n "$value" ] || { echo "no ARG $1 in $dockerfile" >&2; exit 1; }
  echo "$value"
}

pinned=$(arg MAKEMKV_VERSION)
url_base=$(arg MAKEMKV_URL_BASE)
oss_sha=$(arg MAKEMKV_OSS_SHA256)
bin_sha=$(arg MAKEMKV_BIN_SHA256)

html=$(curl -fsSL --retry 3 "$page")
latest=$(grep -oE 'MakeMKV v[0-9]+\.[0-9]+\.[0-9]+ \(' <<<"$html" | head -n 1 \
  | sed -E 's/^MakeMKV v([0-9.]+) \($/\1/') || true
[ -n "$latest" ] || { echo "no MakeMKV version found on $page; has the page changed?" >&2; exit 1; }

newest=$(printf '%s\n%s\n' "$pinned" "$latest" | sort -V | tail -n 1)
if [ "$latest" != "$pinned" ] && [ "$newest" = "$latest" ]; then
  due=true
else
  due=false
fi

echo "pinned=$pinned latest=$latest update_due=$due"
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    echo "pinned=$pinned"
    echo "latest=$latest"
    echo "update_due=$due"
  } >>"$GITHUB_OUTPUT"
fi
[ "$due" = true ] || exit 0

# The new tarballs, hashed. Linux builds are sometimes posted a little after the
# announcement, so a missing one is reported rather than failing the run.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
new_oss= new_bin= missing=
for part in oss bin; do
  file=makemkv-$part-$latest.tar.gz
  if curl -fsSL --retry 3 -o "$tmp/$file" "$url_base/$file"; then
    sha=$(sha256sum "$tmp/$file" | cut -d ' ' -f 1)
    echo "$file sha256 $sha"
    if [ "$part" = oss ]; then new_oss=$sha; else new_bin=$sha; fi
  else
    echo "$file not downloadable yet" >&2
    missing="$missing $url_base/$file"
  fi
done

{
  echo "MakeMKV **$latest** is out; the Dockerfile pins **$pinned**."
  echo
  if [ -z "$missing" ]; then
    echo "Change these lines in \`Dockerfile\`:"
    echo
    echo '```diff'
    echo "-ARG MAKEMKV_VERSION=$pinned"
    echo "+ARG MAKEMKV_VERSION=$latest"
    echo "-ARG MAKEMKV_OSS_SHA256=$oss_sha"
    echo "+ARG MAKEMKV_OSS_SHA256=$new_oss"
    echo "-ARG MAKEMKV_BIN_SHA256=$bin_sha"
    echo "+ARG MAKEMKV_BIN_SHA256=$new_bin"
    echo '```'
    echo
    echo "The hashes are of the tarballs downloaded from $url_base when this check ran."
  else
    echo "These Linux tarballs couldn't be downloaded yet (they're sometimes posted"
    echo "after the announcement), so there are no hashes; the check runs again next week:"
    echo
    for url in $missing; do echo "- $url"; done
  fi
  echo
  echo "- Download page: $page"
  echo "- Linux forum thread (release notes and Linux builds): $forum"
  echo
  echo "To do:"
  echo
  echo "- [ ] Bump the version and both hashes in \`Dockerfile\`"
  echo "- [ ] Build the image"
  echo "- [ ] Test a rip on hestia, including a UHD disc"
  echo "- [ ] Note the new MakeMKV in the release notes"
  echo
  echo "This issue is opened and kept up to date by the weekly MakeMKV update check"
  echo "(\`.github/workflows/makemkv-update-check.yml\`) and closed by it once the"
  echo "Dockerfile pins the newest version."
} >"$body"
echo "wrote $body"
