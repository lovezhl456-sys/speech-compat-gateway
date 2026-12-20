#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$root/scripts/toolchain.sh"
if [[ -z "${MAVEN_REPO_LOCAL:-}" && -d "$media_root/.m2/repository" ]]; then
  MAVEN_REPO_LOCAL="$media_root/.m2/repository"
fi
if [[ -n "${MAVEN_REPO_LOCAL:-}" ]]; then set -- "-Dmaven.repo.local=$MAVEN_REPO_LOCAL" "$@"; fi
exec mvn -B -ntp -f "$root/pom.xml" "$@"
