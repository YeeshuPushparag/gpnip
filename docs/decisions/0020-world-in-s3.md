# ADR 0020 — The world lives in S3; upload is its own command

Status: accepted

## Context

The first run on the generator server created a world of its own and tried to
upload it next to the world a laptop had already uploaded. The uploader refused
(`customers.jsonl already exists with different content`), which is the right
behaviour, but it exposed three gaps:

1. The two worlds differed. Both come from the same seed, but the laptop had
   Faker 37.6 and the image Faker 38.3, and `requirements/generator.txt` allowed
   `>=37,<39`, so any rebuilt image could drift again.
2. S3 held the world's data files but not the manifest that says how the world
   was built, so a server with an empty disk had no way to load it.
3. `gpnip-generate` always generated and then uploaded. When only the upload
   failed, the batch existed on disk and the command refused to run again.

## Decision

1. **Faker is pinned exactly** (`Faker==38.3.0`). A test requires an exact pin.
2. **The uploader also uploads `world/manifest.json`**, with the world files.
3. **`python -m simulation.download`** fetches the world from S3 when the local
   folder has none. It checks every file against the SHA-256 stored on the
   object, works in a temporary folder and renames it only when complete, so a
   failure leaves nothing behind. No world in S3 is not an error: the first run
   creates one.
4. **`gpnip-generate`** runs download, run, upload. **`gpnip-upload`** is new and
   only uploads what is on the disk (extra options such as `--dry-run` and
   `--batches` pass through). Both load their shared steps from
   `/usr/local/lib/gpnip/common.sh`.
5. The scripts are tested by running them against stand-ins for `docker` and
   `aws` (order of steps, exit codes, the retry hint, how the image tag is
   chosen, that the registry password never appears on a command line).

## Consequences

- S3 is the single source of truth for the world. A rebuilt or second server
  continues the same dataset instead of building a different one.
- A world uploaded before this change has no manifest in S3. The next upload of
  an identical world adds it; a world that differs is refused, as before.
- The commands are written at first boot (cloud-init). A running server keeps
  the old ones until it is replaced.
- Pinning Faker means a Faker upgrade is a deliberate change that produces a
  different world; it must come with a new world in S3.
