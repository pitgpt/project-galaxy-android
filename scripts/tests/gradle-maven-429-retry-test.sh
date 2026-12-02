#!/usr/bin/env bash
set -euo pipefail

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
retry_script="$repository_root/scripts/gradle-maven-429-retry.sh"
temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/lila-gradle-retry-test.XXXXXX")"
trap 'rm -rf "$temporary_directory"' EXIT

fake_bin="$temporary_directory/bin"
mkdir -p "$fake_bin"

cat > "$fake_bin/fake-gradle" <<'FAKE_GRADLE'
#!/usr/bin/env bash
set -euo pipefail

count=0
if [[ -f "${FAKE_GRADLE_COUNT_FILE:?}" ]]; then
  count="$(cat "$FAKE_GRADLE_COUNT_FILE")"
fi
count=$((count + 1))
printf '%s' "$count" > "$FAKE_GRADLE_COUNT_FILE"

case "${FAKE_GRADLE_MODE:?}" in
  retry-once)
    if ((count == 1)); then
      echo "Could not GET 'https://repo.maven.apache.org/maven2/net/zetetic/sqlcipher-android/4.20.0/sqlcipher-android-4.20.0.pom'. Received status code 429 from server: Too Many Requests" >&2
      exit 1
    fi
    echo "BUILD SUCCESSFUL"
    ;;
  retry-sqlcipher-missing-once)
    if ((count == 1)); then
      cat >&2 <<'SQLCIPHER_MISSING'
Could not find net.zetetic:sqlcipher-android:4.20.0.
Searched in the following locations:
  - https://dl.google.com/dl/android/maven2/net/zetetic/sqlcipher-android/4.20.0/sqlcipher-android-4.20.0.pom
  - https://repo.maven.apache.org/maven2/net/zetetic/sqlcipher-android/4.20.0/sqlcipher-android-4.20.0.pom
SQLCIPHER_MISSING
      exit 1
    fi
    echo "BUILD SUCCESSFUL"
    ;;
  always-sqlcipher-missing)
    cat >&2 <<'SQLCIPHER_MISSING'
Could not find net.zetetic:sqlcipher-android:4.20.0.
Searched in the following locations:
  - https://repo.maven.apache.org/maven2/net/zetetic/sqlcipher-android/4.20.0/sqlcipher-android-4.20.0.pom
SQLCIPHER_MISSING
    exit 29
    ;;
  other-artifact-not-found)
    echo "Could not find androidx.sqlite:sqlite:99.0.0." >&2
    exit 13
    ;;
  retry-robolectric-once)
    if ((count == 1)); then
      cat >&2 <<'ROBOLECTRIC_FAILURES'
ComfyUiJobMigrationTest > migrationFromVersionFourAddsSubmissionStartedWithFalseDefault FAILED
    java.lang.AssertionError at MavenArtifactFetcher.java:129
        Caused by: java.util.concurrent.ExecutionException at AbstractFuture.java:596
            Caused by: java.io.IOException at HttpURLConnection.java:2059
HttpLilaTurnProviderTest > loadsAuthenticatedHistoryPagesInChronologicalOrder FAILED
    java.lang.AssertionError at MavenArtifactFetcher.java:129
        Caused by: java.util.concurrent.ExecutionException at AbstractFuture.java:596
            Caused by: java.io.IOException at HttpURLConnection.java:2059
> Task :app:testDebugUnitTest FAILED
ROBOLECTRIC_FAILURES
      exit 31
    fi
    echo "BUILD SUCCESSFUL"
    ;;
  fail-without-throttling)
    echo "A deterministic compilation or test failure" >&2
    exit 7
    ;;
  other-repository-429)
    echo "Could not GET 'https://repo1.maven.org/maven2/example/example/1.0/example-1.0.pom'. Received status code 429 from server: Too Many Requests" >&2
    exit 9
    ;;
  always-maven-central-429)
    echo "Could not GET 'https://repo.maven.apache.org/maven2/example/example/1.0/example-1.0.pom'. Received status code 429 from server: Too Many Requests" >&2
    exit 23
    ;;
  mixed-robolectric-and-app-failure)
    cat >&2 <<'MIXED_FAILURES'
HttpLilaTurnProviderTest > loadsAuthenticatedHistoryPagesInChronologicalOrder FAILED
    java.lang.AssertionError at MavenArtifactFetcher.java:129
        Caused by: java.util.concurrent.ExecutionException at AbstractFuture.java:596
            Caused by: java.io.IOException at HttpURLConnection.java:2059
RoomRepositoriesTest > ownerDataDoesNotLeakAcrossAccounts FAILED
    java.lang.AssertionError at RoomRepositoriesTest.kt:214
> Task :app:testDebugUnitTest FAILED
MIXED_FAILURES
    exit 11
    ;;
  *)
    echo "Unknown fake Gradle mode" >&2
    exit 64
    ;;
esac
FAKE_GRADLE

cat > "$fake_bin/sleep" <<'FAKE_SLEEP'
#!/usr/bin/env bash
exit 0
FAKE_SLEEP
chmod 700 "$fake_bin/fake-gradle" "$fake_bin/sleep"
export PATH="$fake_bin:$PATH"

# A Maven Central 429 is retried once and the successful Gradle exit is preserved.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/retry-once.count"
export FAKE_GRADLE_MODE=retry-once
bash "$retry_script" fake-gradle testDebugUnitTest
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "2" ]]

# Only the exact, independently verified SQLCipher 4.20.0 Maven Central POM miss is retried.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/sqlcipher-retry.count"
export FAKE_GRADLE_MODE=retry-sqlcipher-missing-once
bash "$retry_script" fake-gradle connectedDebugAndroidTest
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "2" ]]

# A persistent miss for that exact published coordinate remains bounded to three attempts.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/sqlcipher-bounded.count"
export FAKE_GRADLE_MODE=always-sqlcipher-missing
set +e
bash "$retry_script" fake-gradle connectedDebugAndroidTest
status=$?
set -e
[[ "$status" -eq 29 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "3" ]]

# An unrelated missing artifact is never retried.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/other-missing.count"
export FAKE_GRADLE_MODE=other-artifact-not-found
set +e
bash "$retry_script" fake-gradle connectedDebugAndroidTest
status=$?
set -e
[[ "$status" -eq 13 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "1" ]]

# Robolectric runtime artifact-fetch failures are retried when every failing test
# has the same HttpURLConnection IOException signature.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/robolectric-retry.count"
export FAKE_GRADLE_MODE=retry-robolectric-once
bash "$retry_script" fake-gradle testDebugUnitTest
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "2" ]]

# Ordinary compilation/test failures are returned immediately without retry.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/no-retry.count"
export FAKE_GRADLE_MODE=fail-without-throttling
set +e
bash "$retry_script" fake-gradle assembleDebug
status=$?
set -e
[[ "$status" -eq 7 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "1" ]]

# A 429 from a repository other than Maven Central is not retried.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/other-repository.count"
export FAKE_GRADLE_MODE=other-repository-429
set +e
bash "$retry_script" fake-gradle connectedDebugAndroidTest
status=$?
set -e
[[ "$status" -eq 9 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "1" ]]

# A mixed Robolectric fetch failure and application assertion is not retried.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/mixed-failure.count"
export FAKE_GRADLE_MODE=mixed-robolectric-and-app-failure
set +e
bash "$retry_script" fake-gradle testDebugUnitTest
status=$?
set -e
[[ "$status" -eq 11 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "1" ]]

# Persistent Maven Central throttling is bounded to exactly three attempts.
export FAKE_GRADLE_COUNT_FILE="$temporary_directory/bounded.count"
export FAKE_GRADLE_MODE=always-maven-central-429
set +e
bash "$retry_script" fake-gradle testDebugUnitTest
status=$?
set -e
[[ "$status" -eq 23 ]]
[[ "$(cat "$FAKE_GRADLE_COUNT_FILE")" == "3" ]]

echo "Gradle Maven Central and Robolectric runtime retry wrapper tests passed."
