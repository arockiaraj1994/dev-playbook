#!/usr/bin/env bash
set -euo pipefail

# Example verification gate for {{project}}. Confirm against CI before use.
# Run from the Cargo component. Pass the feature flags for ONE confirmed CI
# configuration, e.g. --no-default-features --features client. Run every CI
# configuration separately; default features are checked if no flags are given.
[[ -f Cargo.toml ]] || { echo "Pending: locate the Cargo manifest." >&2; exit 2; }
locked=()
[[ ! -f Cargo.lock ]] || locked+=(--locked)
cargo fmt --all -- --check
# Enforce unwrap/expect in production targets, then lint tests with the
# checkout's test-only Clippy exception policy.
cargo clippy "${locked[@]}" "$@" -- -D warnings -D clippy::unwrap_used -D clippy::expect_used
cargo clippy "${locked[@]}" --all-targets "$@" -- -D warnings
cargo test "${locked[@]}" "$@"
RUSTDOCFLAGS="-D warnings" cargo doc "${locked[@]}" --no-deps "$@"
cargo deny check advisories bans licenses
echo "OK - listed gates passed for this feature configuration; other CI configurations remain unverified"
