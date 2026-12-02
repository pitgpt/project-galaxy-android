#!/usr/bin/env bash
set -euo pipefail

if (($# == 0)); then
  echo "Usage: bash scripts/gradle-maven-429-retry.sh <command> [args...]" >&2
  exit 64
fi

readonly MAX_ATTEMPTS=3
log_file="$(mktemp "${TMPDIR:-/tmp}/lila-gradle-maven-429.XXXXXX")"
chmod 600 "$log_file"
trap 'rm -f "$log_file"' EXIT

is_pinned_sqlcipher_artifact_resolution_miss() {
  local candidate_log="$1"

  # SQLCipher 4.20.0 is a published Maven Central release, but a transient
  # repository/edge miss can be rendered by Gradle as "Could not find" without
  # preserving the underlying HTTP status. Retry only this exact pinned POM;
  # unrelated or changed coordinates still fail immediately.
  grep -Fq 'Could not find net.zetetic:sqlcipher-android:4.20.0' "$candidate_log" &&
    grep -Fq 'https://repo.maven.apache.org/maven2/net/zetetic/sqlcipher-android/4.20.0/sqlcipher-android-4.20.0.pom' "$candidate_log"
}

is_robolectric_runtime_artifact_fetch_failure() {
  local candidate_log="$1"

  # Robolectric downloads android-all outside Gradle's dependency resolver.
  # Retry only when every reported failing test has this exact network-fetch
  # stack; a mixed run containing an application assertion must fail at once.
  awk '
    /^[[:alnum:]_.$]+[[:space:]]+>[[:space:]].*[[:space:]]FAILED$/ {
      if (in_failure && (!saw_fetcher || !saw_io)) invalid=1
      failures++
      in_failure=1
      saw_fetcher=0
      saw_io=0
      next
    }
    in_failure && /MavenArtifactFetcher\.java:[0-9]+/ { saw_fetcher=1 }
    in_failure && /java\.io\.IOException.*HttpURLConnection\.java:[0-9]+/ { saw_io=1 }
    END {
      if (in_failure && (!saw_fetcher || !saw_io)) invalid=1
      if (failures > 0 && invalid == 0) exit 0
      exit 1
    }
  ' "$candidate_log"
}

for ((attempt = 1; attempt <= MAX_ATTEMPTS; attempt++)); do
  : > "$log_file"
  set +e
  "$@" 2>&1 | tee "$log_file"
  command_status=${PIPESTATUS[0]}
  set -e

  if ((command_status == 0)); then
    exit 0
  fi

  retry_reason=""
  # Retry only observed transient artifact-fetch failures. Gradle dependency
  # resolution reports Maven Central's HTTP 429 explicitly; Robolectric's
  # runtime downloader reports the corresponding IOException in each test.
  if grep -Fq 'repo.maven.apache.org/maven2/' "$log_file" &&
     grep -Eiq 'status code 429|HTTP 429|Too Many Requests' "$log_file"; then
    retry_reason="Maven Central HTTP 429 detected during Gradle dependency resolution"
  elif is_pinned_sqlcipher_artifact_resolution_miss "$log_file"; then
    retry_reason="Maven Central did not resolve the verified SQLCipher Android 4.20.0 POM"
  elif is_robolectric_runtime_artifact_fetch_failure "$log_file"; then
    retry_reason="Robolectric runtime artifact download failed with HttpURLConnection IOException"
  else
    exit "$command_status"
  fi

  if ((attempt == MAX_ATTEMPTS)); then
    echo "$retry_reason persisted after ${MAX_ATTEMPTS} Gradle attempts; stopping." >&2
    exit "$command_status"
  fi

  delay_seconds=$((10 * (1 << (attempt - 1))))
  echo "$retry_reason; retrying attempt $((attempt + 1))/$MAX_ATTEMPTS after ${delay_seconds}s." >&2
  sleep "$delay_seconds"
done
