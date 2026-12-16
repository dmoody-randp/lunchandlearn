#!/usr/bin/env bash
# Shared definition of "which harness files make up the image build context".
# Sourced by deploy.sh (SRC_HASH, to decide whether the image needs a rebuild) and build_image.sh (the source zip
# uploaded to CodeBuild) so that the hash always describes exactly what is shipped. Defined once, here.
#
# The list comes from git (tracked files only: untracked scratch files, build output and secrets never leak into
# the zip), minus the exclusions below. Paths are relative to the repo root and NUL-separated.

# Extended regex of repo-relative paths that are NOT part of the image source.
HARNESS_SRC_EXCLUDE_RE='(^|/)(__pycache__|\.pytest_cache|\.ruff_cache|\.venv|tests|arena-out)/|\.pyc$|(^|/)README\.md$|(^|/)\.env[^/]*$|\.(pem|key)$'

# harness_src_files <repo-root>: NUL-separated, sorted list of files (tracked, present on disk, not excluded).
harness_src_files() {
  local root="$1" f
  git -C "$root" ls-files -z -- harness \
    | grep -zEv "$HARNESS_SRC_EXCLUDE_RE" \
    | sort -z \
    | while IFS= read -r -d '' f; do
        [ -f "$root/$f" ] && printf '%s\0' "$f"
      done
}

# harness_src_hash <repo-root>: first 16 hex chars of a digest over the paths and contents of the source files.
harness_src_hash() {
  local root="$1"
  ( cd "$root" && harness_src_files "$root" | xargs -0 sha256sum | sha256sum | cut -c1-16 )
}
